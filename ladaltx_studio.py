"""Lada-LTX: a desktop GUI and a command line front end for ``lada-ltx_run.py``.

Started by ``LadaLTX.exe`` (GUI) and ``LadaLTX-cli.exe`` (command line) with the bundled
``runtime/python.exe``. This process never imports torch: every job and the system check run
in a separate worker process (``ladaltx_worker.py``), so the window stays responsive and a job
can be paused by stopping that process.

Pause / resume
    lada-ltx keeps each LTX job's finished work in a saved-progress folder. Studio points that
    folder into ``studio_data/work/<job>`` with ``--working-directory``; pausing stops the
    worker, and running the same job again continues from what was saved.
Clean up
    The job writes to ``<name>.partial.<ext>``; when it finishes, the file is renamed to the
    real output name and the job's saved progress, temporary files and log are deleted.

    python ladaltx_studio.py gui
    python ladaltx_studio.py cli --input demo.mp4 --output out.mp4 [lada-ltx options]
    python ladaltx_studio.py cli check | clean | help
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

BIN = Path(__file__).resolve().parent
APP_DIR = BIN.parent
RUNTIME_PY = BIN / "runtime" / ("python.exe" if os.name == "nt" else "python")
if not RUNTIME_PY.exists():
    RUNTIME_PY = Path(sys.executable)
WORKER = BIN / "ladaltx_worker.py"
DATA = APP_DIR / "studio_data"
WORK = DATA / "work"
LOGS = DATA / "logs"
QUEUE_FILE = DATA / "queue.json"
SETTINGS_FILE = DATA / "settings.json"
CHECK_FILE = DATA / "last_check.json"
ICON_ICO = BIN / "assets" / "lada-ltx-app.ico"
ICON_PNG = BIN / "assets" / "lada-ltx-app.png"

APP_NAME = "Lada-LTX"
DEFAULT_MODEL = "ltx-8step"
MODELS = ["ltx-8step"]  # the only model shipped: model_weights/ltx-restore/lada-ltx.safetensors
DEFAULT_PATTERN = "{original}_restored.mp4"
VIDEO_EXTS = {
    ".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".ts", ".m2ts", ".mts",
    ".mpg", ".mpeg", ".3gp", ".ogv", ".vob", ".f4v",
}
CHECKS = (
    ("ascii_path", "Install Path (must be ASCII-only)"),
    ("ffprobe", "FFprobe"),
    ("gpu", "GPU"),
    ("cuda", "GPU Runtime"),
    ("driver", "GPU Driver Version"),
    ("sysmem", "NVIDIA memory fallback setting"),
)
WARNING_ONLY = {"sysmem"}
MISMATCH_TEXT = "Saved progress no longer matches"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# =========================================================================== shared helpers
def ensure_dirs() -> None:
    for d in (DATA, WORK, LOGS):
        d.mkdir(parents=True, exist_ok=True)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def partial_path(output: Path) -> Path:
    return output.with_name(f"{output.stem}.partial{output.suffix}")


def output_for(input_path: Path, pattern: str, folder: str | None) -> Path:
    pattern = (pattern or DEFAULT_PATTERN).strip() or DEFAULT_PATTERN
    name = pattern.replace("{original}", input_path.stem)
    if not Path(name).suffix:
        name += ".mp4"
    base = Path(folder) if folder else input_path.parent
    return base / name


def worker_env() -> dict:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env.pop("LADA_LTX_REEXECED", None)
    return env


def kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True, creationflags=NO_WINDOW, check=False,
        )
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            proc.kill()


def remove_tree(path: Path) -> None:
    shutil.rmtree(path, ignore_errors=True)


def cleanup_job_files(work_dir: Path, output: Path | None, log: Path | None, keep_partial: bool = False) -> None:
    """Remove everything a job left behind: saved progress, temp files, its log and (unless
    asked to keep it) the unfinished partial output."""
    remove_tree(work_dir)
    if log is not None:
        try:
            log.unlink(missing_ok=True)
        except OSError:
            pass
    if output is not None:
        part = partial_path(output)
        if not keep_partial:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
        # saved progress written next to the output (runs without --working-directory)
        try:
            for stray in output.parent.glob(f".{part.stem}*.lada-ltx-resume"):
                remove_tree(stray)
        except OSError:
            pass


def fmt_seconds(sec: float | None) -> str:
    if not sec or sec <= 0:
        return ""
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


TQDM_LTX = re.compile(r"LTX (\d)/(\d) (\w+):\s*(\d+)%")
TQDM_VIDEO = re.compile(r"Processing video:\s*(\d+)%")
STAGE_NAMES = {"speed_test": "Speed test", "scan": "Scanning", "encode": "Encoding",
               "denoise": "Restoring", "decode": "Decoding"}


class OutputParser:
    """Turns the worker's output into progress updates. Prefers the structured ``@@LADA``
    lines; falls back to the console progress bars."""

    def __init__(self) -> None:
        self.structured = False
        self.percent = 0.0
        self.left = 0.0
        self.stage_parts: tuple = ("", 0, 0, 0.0)
        self.mismatch_dir: str | None = None
        self.last_lines: list[str] = []
        self.carried = False
        """True while ``percent`` is the saved value of a paused job: the resumed worker's
        first real progress replaces it (it may be lower), after which progress only grows."""

    def _set_percent(self, value: float, stage_name: str = "") -> None:
        value = min(100.0, value)
        if self.carried:
            if stage_name == "speed_test":
                return  # the speed test reports 0 for the run; keep showing the saved share
            self.carried = False
            self.percent = value
        else:
            self.percent = max(self.percent, value)

    def feed(self, line: str) -> tuple[str, dict | None]:
        """Returns (kind, data); kind is 'event', 'progress', 'text' or ''."""
        line = line.rstrip()
        if not line:
            return "", None
        if line.startswith("@@LADA "):
            try:
                data = json.loads(line[7:])
            except ValueError:
                return "", None
            if data.get("kind") == "progress":
                self.structured = True
                st = data.get("stage") or {}
                # The worker reports a resumed run's fraction of the whole job (saved work
                # included), so it is used as is; see _set_percent for the saved percent.
                self._set_percent(100.0 * min(1.0, max(0.0, float(data.get("fraction", 0)))),
                                  str(st.get("name", "")))
                self.left = float(data.get("left") or 0)
                self.stage_parts = (str(st.get("name", "")), int(st.get("number") or 0), int(st.get("count") or 0),
                                    100 * float(st.get("fraction") or 0))
                return "progress", data
            return "event", data
        if MISMATCH_TEXT in line:
            m = re.search(r"matches the input, settings or app version: (.+?)(?:\. Run lada-ltx|$)", line)
            self.mismatch_dir = m.group(1).strip() if m else ""
        if not self.structured:
            m = TQDM_LTX.search(line)
            if m:
                n, c, name, pct = int(m.group(1)), int(m.group(2)), m.group(3), int(m.group(4))
                self._set_percent(100.0 * ((n - 1) + pct / 100.0) / max(c, 1), name)
                self.stage_parts = (name, n, c, float(pct))
                return "progress", None
            m = TQDM_VIDEO.search(line)
            if m:
                self._set_percent(float(m.group(1)))
                self.stage_parts = ("denoise", 0, 0, float(m.group(1)))
                return "progress", None
        if "%|" not in line:
            self.last_lines.append(line)
            self.last_lines = self.last_lines[-40:]
        return "text", None

    def stage_text(self, tr=None) -> str:
        name, n, c, pct = self.stage_parts
        # one decimal while small: a long pass moves well under 1% per update
        shown = f"{pct:.1f}%" if 0 < pct < 10 else f"{pct:.0f}%"
        if tr is None:
            label = STAGE_NAMES.get(name, name.title())
            return (f"Pass {n}/{c} · " if c else "") + f"{label} {shown}"
        label = tr("stage_" + name) if name in STAGE_NAMES else name.title()
        return (tr("stage_pass", n=n, c=c) + " · " if c else "") + f"{label} {shown}"

    def error_summary(self) -> str:
        for line in reversed(self.last_lines):
            low = line.lower()
            if "error" in low or "exception" in low or "failed" in low:
                return line[:300]
        return self.last_lines[-1][:300] if self.last_lines else "The worker stopped unexpectedly."


def split_stream(stream, on_line, on_raw=None) -> None:
    """Read a byte stream and call ``on_line`` for each line, splitting on \\r and \\n (tqdm
    redraws with \\r). ``on_raw`` gets the untouched text chunks."""
    buf = ""
    while True:
        chunk = stream.read1(4096) if hasattr(stream, "read1") else stream.read(4096)
        if not chunk:
            break
        text = chunk.decode("utf-8", errors="replace")
        if on_raw:
            on_raw(text)
        buf += text
        parts = re.split(r"[\r\n]", buf)
        buf = parts.pop()
        for part in parts:
            _emit_line(part, on_line)
    if buf:
        _emit_line(buf, on_line)


def _emit_line(line: str, on_line) -> None:
    """The worker's stdout and stderr share one pipe, and tqdm redraws its bar with a bare
    \\r and no newline, so a protocol line written while a bar is shown arrives glued to the
    end of the bar's text ("LTX 3/4 denoise: 0%|...| 13/18264@@LADA {...}"). Split it off so
    the protocol line is seen on its own."""
    idx = line.find("@@LADA ")
    if idx > 0:
        if line[:idx].strip():
            on_line(line[:idx])
        line = line[idx:]
    on_line(line)


def start_worker(args: list[str], *, gui: bool) -> subprocess.Popen:
    kwargs = dict(
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        cwd=str(BIN), env=worker_env(),
    )
    if os.name == "nt":
        if gui:
            kwargs["creationflags"] = NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        if gui:
            kwargs["start_new_session"] = True
    return subprocess.Popen([str(RUNTIME_PY), "-u", str(WORKER), *args], **kwargs)


def job_command(input_path: Path, output: Path, model: str, work_dir: Path, extra: list[str]) -> list[str]:
    return [
        "--input", str(input_path),
        "--output", str(partial_path(output)),
        "--restoration-model-name", model,
        "--working-directory", str(work_dir),
        *extra,
    ]


# =========================================================================== job model
@dataclass
class Job:
    input: str
    output: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = "queued"          # queued | running | paused | done | failed
    percent: float = 0.0
    message: str = ""
    model: str = ""                 # fixed the first time the job starts
    extra: list = field(default_factory=list)
    started_once: bool = False

    @property
    def work_dir(self) -> Path:
        return WORK / self.id

    @property
    def log_path(self) -> Path:
        return LOGS / f"{self.id}.log"

    @classmethod
    def from_dict(cls, d: dict) -> "Job":
        known = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**known)


# =========================================================================== CLI
CLI_USAGE = f"""{APP_NAME} - command line

  LadaLTX-cli.exe --input demo.mp4 --output out.mp4 [lada-ltx options]
      Restore a video (default model: {DEFAULT_MODEL}). Press Ctrl+C to pause;
      run the same command again to resume from the saved progress.
      Cache files are removed when the job finishes.

  LadaLTX-cli.exe check        Run the system check
  LadaLTX-cli.exe clean        Delete all saved progress and cache files
  LadaLTX-cli.exe gui          Open the GUI
  LadaLTX-cli.exe lada-help    Show every lada-ltx option

  --output defaults to <input name>_restored.mp4 next to the input.
"""


def cli_check() -> int:
    print("Running system check (this loads the GPU runtime, ~10-30 s)...\n")
    proc = start_worker(["--syscheck"], gui=False)
    results = {}
    labels = dict(CHECKS)

    def on_line(line: str) -> None:
        if not line.startswith("@@LADA "):
            return
        try:
            data = json.loads(line[7:])
        except ValueError:
            return
        if data.get("kind") == "check":
            key = data["key"]
            ok = data["ok"]
            results[key] = (ok, data.get("detail", ""))
            mark = "OK  " if ok else ("WARN" if key in WARNING_ONLY else "FAIL")
            print(f"  [{mark}] {labels.get(key, key):<36} {data.get('detail', '')}")

    split_stream(proc.stdout, on_line)
    proc.wait()
    write_json(CHECK_FILE, {"time": time.time(), "results": results})
    failed = [k for k, (ok, _) in results.items() if not ok and k not in WARNING_ONLY]
    missing = [k for k, _ in CHECKS if k not in results]
    print()
    if failed or missing:
        print("System check FAILED: " + ", ".join(labels.get(k, k) for k in failed + missing))
        return 1
    print("System is ready.")
    return 0


def cli_clean() -> int:
    jobs = read_json(QUEUE_FILE, [])
    remove_tree(WORK)
    remove_tree(LOGS)
    for d in jobs:
        try:
            j = Job.from_dict(d)
            if j.output and j.status != "done":
                partial_path(Path(j.output)).unlink(missing_ok=True)
        except Exception:
            pass
    QUEUE_FILE.unlink(missing_ok=True)
    ensure_dirs()
    print("Removed all saved progress, logs and cache files.")
    return 0


def cli_run(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="LadaLTX-cli.exe", add_help=False)
    parser.add_argument("--input")
    parser.add_argument("--output")
    parser.add_argument("--restoration-model-name", default=DEFAULT_MODEL)
    parser.add_argument("--working-directory")
    known, extra = parser.parse_known_args(argv)
    if not known.input:
        print(CLI_USAGE)
        return 2
    input_path = Path(known.input).expanduser().resolve()
    if not input_path.exists():
        print(f"Input not found: {input_path}")
        return 2

    folder_mode = input_path.is_dir()
    if folder_mode:
        output = Path(known.output).expanduser().resolve() if known.output else input_path / "restored"
    else:
        output = (Path(known.output).expanduser().resolve() if known.output
                  else output_for(input_path, DEFAULT_PATTERN, None))
        output.parent.mkdir(parents=True, exist_ok=True)

    key = hashlib.sha256(str(output).lower().encode()).hexdigest()[:10]
    work_dir = Path(known.working_directory).resolve() if known.working_directory else WORK / f"cli-{key}"
    work_dir.mkdir(parents=True, exist_ok=True)
    log_path = LOGS / f"cli-{key}.log"
    resuming = any(work_dir.rglob("*.pt"))

    if folder_mode:
        args = ["--input", str(input_path), "--output", str(output),
                "--restoration-model-name", known.restoration_model_name,
                "--working-directory", str(work_dir), *extra]
    else:
        args = job_command(input_path, output, known.restoration_model_name, work_dir, extra)

    print(f"{APP_NAME}")
    print(f"  Input : {input_path}")
    print(f"  Output: {output}")
    print(f"  Model : {known.restoration_model_name}")
    if resuming:
        print("  Resuming from saved progress.")
    print("  Press Ctrl+C to pause (run the same command again to resume).\n")

    while True:
        interrupted = {"count": 0, "time": 0.0}
        proc = start_worker(args, gui=False)

        def on_sigint(signum, frame):
            interrupted["count"] += 1
            interrupted["time"] = time.monotonic()
            if interrupted["count"] == 1:
                sys.stdout.write("\nPausing... (progress is being saved)\n")
                sys.stdout.flush()
            else:
                kill_tree(proc)

        previous = signal.signal(signal.SIGINT, on_sigint)
        parser_ = OutputParser()
        log = open(log_path, "a", encoding="utf-8", errors="replace")

        def on_line(line: str) -> None:
            parser_.feed(line)
            if not line.startswith("@@LADA"):
                log.write(line + "\n")

        def on_raw(text: str) -> None:
            # pass everything through except our own protocol lines
            out = re.sub(r"@@LADA [^\r\n]*(?:\r\n|\n|\r)?", "", text)
            if out:
                sys.stdout.write(out)
                sys.stdout.flush()

        reader = threading.Thread(target=split_stream, args=(proc.stdout, on_line, on_raw), daemon=True)
        reader.start()
        while proc.poll() is None:
            time.sleep(0.2)
            if interrupted["count"] and time.monotonic() - interrupted["time"] > 8:
                kill_tree(proc)
        reader.join(timeout=5)
        log.close()
        signal.signal(signal.SIGINT, previous)
        code = proc.returncode

        if interrupted["count"]:
            print("\nPaused. Saved progress is kept - run the same command again to resume.")
            return 130
        if code == 0:
            if not folder_mode:
                part = partial_path(output)
                if part.exists():
                    os.replace(part, output)
            cleanup_job_files(work_dir, None if folder_mode else output, log_path)
            print(f"\nDone: {output}")
            print("Cache files cleaned up.")
            return 0
        if parser_.mismatch_dir is not None:
            print("\nSaved progress for this output was made with a different input, settings or version.")
            try:
                answer = input("Discard it and start over? [y/N] ").strip().lower()
            except EOFError:
                answer = ""
            if answer in ("y", "yes"):
                remove_tree(work_dir)
                if parser_.mismatch_dir:
                    remove_tree(Path(parser_.mismatch_dir))
                work_dir.mkdir(parents=True, exist_ok=True)
                continue
            return 1
        print(f"\nFailed (exit code {code}). Saved progress is kept. Log: {log_path}")
        return code or 1


def cli_main(argv: list[str]) -> int:
    ensure_dirs()
    if not argv or argv[0] in ("help", "-h", "--help", "/?"):
        print(CLI_USAGE)
        return 0
    cmd = argv[0].lower()
    if cmd == "check":
        return cli_check()
    if cmd == "clean":
        return cli_clean()
    if cmd == "gui":
        return gui_main()
    if cmd in ("lada-help", "--lada-help"):
        proc = subprocess.run([str(RUNTIME_PY), str(WORKER), "--help"], cwd=str(BIN), env=worker_env())
        return proc.returncode
    return cli_run(argv)


# =========================================================================== GUI
class C:
    BG = "#f4f5f9"
    PANEL = "#ffffff"
    CARD = "#f1f3f8"
    CARD_HI = "#e6e9f1"
    BORDER = "#e4e7ee"
    BORDER_HI = "#cdd3df"
    PRIMARY = "#0f766e"
    PRIMARY_HOVER = "#115e59"
    PRIMARY_SOFT = "#ccfbf1"
    TEXT = "#111827"
    TEXT_2 = "#4b5563"
    TEXT_3 = "#8a93a5"
    OK = "#16a34a"
    RUN = "#0d9488"
    WARN = "#d97706"
    ERR = "#e11d48"
    PAUSE = "#f59e0b"


STATUS_COLORS = {
    "queued": ("#64748b", "#eef1f6"),
    "running": ("#0f766e", "#ccfbf1"),
    "paused": ("#b45309", "#fef3c7"),
    "done": ("#15803d", "#dcfce7"),
    "failed": ("#be123c", "#ffe4e6"),
}


def _prepare_gui_runtime() -> None:
    """The bundled runtime ships Tcl/Tk scripts in runtime/tcl and runtime/tk and the
    customtkinter helpers in .pydeps; point Python and Tcl at them."""
    runtime = BIN / "runtime"
    if (runtime / "tcl" / "init.tcl").exists():
        os.environ.setdefault("TCL_LIBRARY", str(runtime / "tcl"))
    if (runtime / "tk" / "tk.tcl").exists():
        os.environ.setdefault("TK_LIBRARY", str(runtime / "tk"))
    for extra in (runtime / "Lib", BIN / ".pydeps"):
        if extra.is_dir() and str(extra) not in sys.path:
            sys.path.append(str(extra))


def _gui_crash_report(exc: BaseException) -> None:
    """The GUI has no console: write the error to a file and show it in a message box."""
    import traceback
    text = "".join(traceback.format_exception(exc))
    try:
        ensure_dirs()
        (DATA / "gui_error.log").write_text(text, encoding="utf-8")
    except OSError:
        pass
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f"{text[-1500:]}\n\nLog: {DATA / 'gui_error.log'}",
                                             f"{APP_NAME} could not start", 0x10)
        except Exception:
            pass


def gui_main() -> int:
    _prepare_gui_runtime()
    try:
        return _gui_main()
    except Exception as exc:
        _gui_crash_report(exc)
        return 1


def _gui_main() -> int:
    ensure_dirs()
    import tkinter as tk
    from tkinter import filedialog, messagebox

    import customtkinter as ctk

    import ladaltx_i18n as i18n
    from ladaltx_i18n import t

    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD
        dnd_base = TkinterDnD.DnDWrapper
    except Exception:  # drag and drop is optional
        DND_FILES, TkinterDnD, dnd_base = None, None, object

    settings = {"model": DEFAULT_MODEL, "pattern": DEFAULT_PATTERN, "folder": "", "extra": "",
                **read_json(SETTINGS_FILE, {})}
    i18n.set_language(settings.get("language") or i18n.detect_language())

    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LadaLTX.Studio")
        except Exception:
            pass

    # ---- single instance
    lock_handle = None

    def _startup_message(text: str, error: bool = False) -> None:
        root = tk.Tk()
        root.withdraw()
        (messagebox.showerror if error else messagebox.showinfo)(APP_NAME, text)
        root.destroy()

    # Opening the lock file fails when the data folder is not writable (e.g. permissions),
    # which is a different problem from another copy already holding the lock.
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        lock_handle = open(DATA / "gui.lock", "a+")
    except OSError as e:
        _startup_message(t("dlg_data_not_writable", folder=str(DATA),
                           error=e.strerror or str(e)), error=True)
        return 1
    try:
        if os.name == "nt":
            import msvcrt
            lock_handle.seek(0)
            msvcrt.locking(lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock_handle.close()
        _startup_message(t("dlg_already_open"))
        return 0

    ctk.set_appearance_mode("light")

    def F(size=14, weight="normal"):
        return ctk.CTkFont(family=i18n.ui_font(), size=size, weight=weight)

    class SystemCheckDialog(ctk.CTkToplevel):
        def __init__(self, app: "StudioApp"):
            super().__init__(app)
            self.app = app
            self.title(t("sys_check"))
            self.configure(fg_color=C.BG)
            self.geometry("640x680")
            self.minsize(560, 640)
            self.transient(app)
            try:
                if ICON_ICO.exists() and os.name == "nt":
                    self.after(250, lambda: self.iconbitmap(str(ICON_ICO)))
            except Exception:
                pass

            head = ctk.CTkFrame(self, fg_color="transparent")
            head.pack(fill="x", padx=24, pady=(22, 4))
            ctk.CTkLabel(head, text=t("sys_check"), font=F(20, "bold"), text_color=C.TEXT).pack(anchor="w")
            self.summary = ctk.CTkLabel(head, text="", font=F(13), text_color=C.TEXT_2, anchor="w",
                                        justify="left", wraplength=560)
            self.summary.pack(anchor="w", pady=(2, 0))

            box = ctk.CTkFrame(self, fg_color=C.PANEL, corner_radius=12, border_width=1, border_color=C.BORDER)
            box.pack(fill="both", expand=True, padx=24, pady=12)
            self.rows = {}
            for i, (key, _label) in enumerate(CHECKS):
                row = ctk.CTkFrame(box, fg_color="transparent")
                row.pack(fill="x", padx=18, pady=(14 if i == 0 else 6, 6))
                icon = ctk.CTkLabel(row, text="•", width=28, font=F(18, "bold"), text_color=C.TEXT_3)
                icon.pack(side="left", anchor="n")
                col = ctk.CTkFrame(row, fg_color="transparent")
                col.pack(side="left", fill="x", expand=True)
                ctk.CTkLabel(col, text=t("chk_" + key), font=F(15), text_color=C.TEXT, anchor="w").pack(anchor="w")
                detail = ctk.CTkLabel(col, text="", font=F(12), text_color=C.TEXT_3, anchor="w",
                                      justify="left", wraplength=480)
                detail.pack(anchor="w")
                self.rows[key] = (icon, detail)

            foot = ctk.CTkFrame(self, fg_color="transparent")
            foot.pack(fill="x", padx=24, pady=(0, 20))
            ctk.CTkButton(foot, text=t("chk_close"), width=110, height=38, fg_color=C.CARD, hover_color=C.CARD_HI,
                          text_color=C.TEXT,
                          border_width=1, border_color=C.BORDER_HI, font=F(14), command=self.destroy
                          ).pack(side="right")
            self.rerun = ctk.CTkButton(foot, text=t("chk_rerun"), width=130, height=38, fg_color=C.PRIMARY,
                                       hover_color=C.PRIMARY_HOVER, font=F(14, "bold"),
                                       command=lambda: self.app.run_system_check())
            self.rerun.pack(side="right", padx=(0, 10))
            self.refresh()
            self.after(100, self._grab)

        def _grab(self):
            try:
                self.grab_set()
            except Exception:
                pass

        def refresh(self):
            res = self.app.check_results
            running = self.app.check_running
            for key, (icon, detail) in self.rows.items():
                if key in res:
                    ok, text = res[key]
                    if ok:
                        icon.configure(text="✓", text_color=C.OK)
                    elif key in WARNING_ONLY:
                        icon.configure(text="!", text_color=C.WARN)
                    else:
                        icon.configure(text="✗", text_color=C.ERR)
                    detail.configure(text=text)
                elif running and key == self.app.check_current:
                    icon.configure(text="◌", text_color=C.PRIMARY)
                    detail.configure(text=t("sys_checking"))
                else:
                    icon.configure(text="•", text_color=C.TEXT_3)
                    detail.configure(text=t("chk_waiting") if running else t("chk_not_run"))
            self.rerun.configure(state="disabled" if running else "normal")
            self.summary.configure(text=self.app.check_summary_text())

    class Ring(tk.Canvas):
        """Circular progress indicator with the percentage in the middle."""

        def __init__(self, master, size=120, thickness=10):
            super().__init__(master, width=size, height=size, bg=C.PANEL, highlightthickness=0, bd=0)
            self.size, self.th = size, thickness
            self.value, self.color, self.label = 0.0, C.PRIMARY, None
            self.draw()

        def set(self, value):
            self.value = max(0.0, min(1.0, float(value)))
            self.draw()

        def configure(self, cnf=None, **kw):  # accepts progress_color / text like CTk widgets
            if "progress_color" in kw:
                self.color = kw.pop("progress_color")
            if "text" in kw:
                self.label = kw.pop("text") or None
            if kw or cnf:
                super().configure(cnf, **kw)
            self.draw()

        def draw(self):
            self.delete("all")
            pad = self.th / 2 + 2
            box = (pad, pad, self.size - pad, self.size - pad)
            self.create_oval(*box, outline=C.CARD_HI, width=self.th)
            if self.value > 0:
                extent = -359.9 * self.value
                self.create_arc(*box, start=90, extent=extent, style="arc", outline=self.color, width=self.th)
            pct = self.label if self.label else f"{self.value * 100:.0f}%"
            self.create_text(self.size / 2, self.size / 2, text=pct, fill=C.TEXT,
                             font=(i18n.ui_font(), 19 if len(pct) > 3 else 21, "bold"))

    class JobRow(ctk.CTkFrame):
        def __init__(self, master, app: "StudioApp", job: Job):
            super().__init__(master, fg_color=C.PANEL, corner_radius=12, border_width=1, border_color=C.BORDER)
            self.app, self.job = app, job
            self.grid_columnconfigure(1, weight=1)
            self.dot = ctk.CTkLabel(self, text="●", width=22, font=F(14), text_color=C.TEXT_3)
            self.dot.grid(row=0, column=0, rowspan=2, padx=(16, 8), pady=12, sticky="n")
            self.name = ctk.CTkLabel(self, text=Path(job.input).name, font=F(14, "bold"), text_color=C.TEXT,
                                     anchor="w")
            self.name.grid(row=0, column=1, sticky="ew", pady=(10, 0))
            self.sub = ctk.CTkLabel(self, text="", font=F(12), text_color=C.TEXT_3, anchor="w")
            self.sub.grid(row=1, column=1, sticky="ew", pady=(0, 2))
            self.bar = ctk.CTkProgressBar(self, height=4, corner_radius=2, fg_color=C.CARD,
                                          progress_color=C.PRIMARY)
            self.bar.grid(row=2, column=0, columnspan=3, sticky="ew", padx=16, pady=(4, 12))
            right = ctk.CTkFrame(self, fg_color="transparent")
            right.grid(row=0, column=2, rowspan=2, padx=(12, 10), sticky="e")
            self.chip = ctk.CTkLabel(right, text="", corner_radius=12, height=26, font=F(12, "bold"))
            self.chip.pack(side="left", padx=(0, 6))
            self.action = ctk.CTkButton(right, text="", width=34, height=30, fg_color="transparent",
                                        hover_color=C.CARD, text_color=C.TEXT_2, font=F(13),
                                        command=self.on_action)
            self.action.pack(side="left")
            self.retry = ctk.CTkButton(right, text=t("retry"), width=70, height=30, fg_color=C.PRIMARY,
                                       hover_color=C.PRIMARY_HOVER, text_color="#ffffff", font=F(13),
                                       command=lambda: app.retry_job(job))
            self.remove = ctk.CTkButton(right, text="✕", width=30, height=30, fg_color="transparent",
                                        hover_color="#ffe4e6", text_color=C.TEXT_3, font=F(13),
                                        text_color_disabled=C.BORDER, command=lambda: app.remove_job(job))
            self.remove.pack(side="left")
            self.update_view()

        def on_action(self):
            j = self.job
            if j.status == "done":
                self.app.open_folder(Path(j.output))
            elif j.status == "failed":
                self.app.show_log(j)

        def update_view(self):
            j = self.job
            fg, bg = STATUS_COLORS.get(j.status, STATUS_COLORS["queued"])
            text = t("st_" + j.status) if j.status in STATUS_COLORS else j.status
            if j.status == "running" and j.percent > 0:
                text = f"{text} · {j.percent:.0f}%"
            elif j.status == "paused" and j.percent > 0:
                text = t("st_paused_pct", p=f"{j.percent:.0f}")
            self.chip.configure(text=f"   {text}   ", text_color=fg, fg_color=bg)
            self.dot.configure(text_color=fg)
            out = Path(j.output) if j.output else None
            sub = f"→ {out.name}    {out.parent}" if out else ""
            held = getattr(j, "held", False) and j.status in ("paused", "queued")
            if (j.status in ("failed", "running") or held) and j.message:
                sub = j.message
            self.sub.configure(text=sub, text_color=C.ERR if j.status == "failed" or held else C.TEXT_3)
            self.bar.configure(progress_color={"done": C.OK, "failed": C.ERR, "paused": C.PAUSE}.get(j.status, C.PRIMARY))
            self.bar.set(1.0 if j.status == "done" else j.percent / 100.0)
            self.configure(border_color=C.PRIMARY if j.status == "running" else C.BORDER,
                           fg_color="#f0fdfa" if j.status == "running" else C.PANEL)
            if j.status == "done":
                self.action.configure(text=t("open_folder"), width=90, state="normal")
            elif j.status == "failed":
                self.action.configure(text=t("view_log"), width=90, state="normal")
            else:
                self.action.configure(text="", width=4, state="disabled")
            if j.status == "failed" and not self.app.processing:
                self.retry.pack(side="left", padx=(0, 4), before=self.action)
            else:
                self.retry.pack_forget()
            self.remove.configure(state="disabled" if j.status == "running" else "normal")


    class StudioApp(ctk.CTk, dnd_base):
        def __init__(self):
            super().__init__()
            self.dnd_ok = False
            if TkinterDnD is not None:
                try:
                    self.TkdndVersion = TkinterDnD._require(self)
                    self.dnd_ok = True
                except Exception:
                    self.dnd_ok = False
            self.title(APP_NAME)
            self.configure(fg_color=C.BG)
            self.geometry("1200x820")
            self.minsize(1040, 740)
            try:
                if ICON_ICO.exists() and os.name == "nt":
                    self.iconbitmap(str(ICON_ICO))
                elif ICON_PNG.exists():
                    self._icon_img = tk.PhotoImage(file=str(ICON_PNG))
                    self.iconphoto(True, self._icon_img)
            except Exception:
                pass

            self.settings = settings
            self.jobs: list[Job] = [Job.from_dict(d) for d in read_json(QUEUE_FILE, []) if d.get("input")]
            for j in self.jobs:
                if j.status == "running":
                    j.status = "paused"
            self.rows: dict[str, JobRow] = {}
            self.events: queue.Queue = queue.Queue()
            self.proc: subprocess.Popen | None = None
            self.current: Job | None = None
            self.parser: OutputParser | None = None
            self.processing = False        # the queue is being worked through
            self.pause_requested = False
            self.quit_after_pause = False
            self.job_started_at = 0.0
            self.log_file = None
            saved_check = read_json(CHECK_FILE, {})
            self.check_results: dict[str, tuple[bool, str]] = {
                k: tuple(v) for k, v in (saved_check.get("results") or {}).items()}
            self.check_time = saved_check.get("time")
            self.check_running = False
            self.check_current = ""
            self.check_dialog: SystemCheckDialog | None = None

            self.model_var = tk.StringVar(value=DEFAULT_MODEL)
            self.folder_var = tk.StringVar(value=self.settings.get("folder", ""))
            self.pattern_var = tk.StringVar(value=self.settings.get("pattern", DEFAULT_PATTERN))
            self.extra_var = tk.StringVar(value=self.settings.get("extra", ""))
            self.save_custom = bool(self.settings.get("folder"))

            self.build_ui()
            self.protocol("WM_DELETE_WINDOW", self.on_close)
            self.after(80, self.poll)
            if not self.check_results:
                self.after(600, self.run_system_check)
            if any(j.status == "paused" for j in self.jobs):
                self.after(400, self.offer_resume)

        # ------------------------------------------------------------------ layout
        def build_ui(self):
            for w in self.winfo_children():
                if not isinstance(w, tk.Toplevel):
                    w.destroy()
            self.rows = {}
            self._build()
            self.refresh_outputs()
            self.render_jobs()
            self.update_check_button()
            self.update_footer()

        def change_language(self, name: str):
            name = name.replace("🌐", "").strip()
            code = next((c for c, n in i18n.LANGUAGES.items() if n == name), "en")
            if code == i18n.get_language():
                return
            i18n.set_language(code)
            self.settings["language"] = code
            write_json(SETTINGS_FILE, self.settings)
            if self.check_dialog is not None:
                try:
                    self.check_dialog.destroy()
                except Exception:
                    pass
                self.check_dialog = None
            self.build_ui()

        def _build(self):
            self.grid_columnconfigure(0, weight=1)
            self.grid_rowconfigure(1, weight=1)

            # ---- top bar
            bar = ctk.CTkFrame(self, fg_color=C.BG, corner_radius=0, height=70)
            bar.grid(row=0, column=0, sticky="ew", padx=28, pady=(14, 0))
            bar.grid_columnconfigure(1, weight=1)
            right = ctk.CTkFrame(bar, fg_color="transparent")
            right.grid(row=0, column=2, sticky="e")
            self.check_btn = ctk.CTkButton(right, text=t("sys_check"), height=38, width=190, corner_radius=19,
                                           fg_color=C.PANEL, hover_color=C.CARD, border_width=1,
                                           border_color=C.BORDER_HI, text_color=C.TEXT, font=F(13),
                                           command=self.open_check_dialog)
            self.check_btn.pack(side="right")
            self.lang_menu = ctk.CTkOptionMenu(
                right, values=list(i18n.LANGUAGES.values()), width=140, height=38, corner_radius=19,
                fg_color=C.PANEL, button_color=C.PANEL, button_hover_color=C.CARD, dropdown_fg_color=C.PANEL,
                dropdown_hover_color=C.CARD, dropdown_text_color=C.TEXT, text_color=C.TEXT, font=F(13),
                dropdown_font=F(13), command=self.change_language)
            self.lang_menu.set("🌐  " + i18n.LANGUAGES[i18n.get_language()])
            self.lang_menu.pack(side="right", padx=(0, 10))

            # ---- content
            body = ctk.CTkFrame(self, fg_color="transparent")
            body.grid(row=1, column=0, sticky="nsew", padx=28, pady=(14, 24))
            body.grid_columnconfigure(0, weight=1)
            body.grid_columnconfigure(1, weight=0, minsize=320)
            body.grid_rowconfigure(1, weight=1)

            # hero: progress ring + status + controls
            hero = ctk.CTkFrame(body, fg_color=C.PANEL, corner_radius=18, border_width=1, border_color=C.BORDER)
            hero.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 18))
            hero.grid_columnconfigure(1, weight=1)
            self.main_bar = Ring(hero, size=124, thickness=11)
            self.main_bar.grid(row=0, column=0, rowspan=3, padx=(26, 24), pady=22)
            self.status_pct = self.main_bar  # the ring shows the percentage
            self.status_title = ctk.CTkLabel(hero, text="", font=F(20, "bold"), text_color=C.TEXT, anchor="w",
                                             justify="left")
            self.status_title.grid(row=0, column=1, sticky="sw", pady=(30, 0))
            self.status_detail = ctk.CTkLabel(hero, text="", font=F(13), text_color=C.TEXT_2, anchor="w",
                                              justify="left", wraplength=560)
            self.status_detail.grid(row=1, column=1, sticky="nw", pady=(4, 0))
            btns = ctk.CTkFrame(hero, fg_color="transparent")
            btns.grid(row=2, column=1, sticky="w", pady=(12, 24))
            self.run_btn = ctk.CTkButton(btns, text=t("btn_start"), width=170, height=44, corner_radius=10,
                                         fg_color=C.PRIMARY, hover_color=C.PRIMARY_HOVER, font=F(15, "bold"),
                                         command=self.on_run_button)
            self.run_btn.pack(side="left")
            self.quit_btn = ctk.CTkButton(btns, text=t("btn_pause_exit"), width=150, height=44, corner_radius=10,
                                          fg_color=C.PANEL, hover_color=C.CARD, border_width=1,
                                          border_color=C.BORDER_HI, text_color=C.TEXT_2, font=F(13),
                                          text_color_disabled=C.TEXT_3, command=self.pause_and_exit)
            self.quit_btn.pack(side="left", padx=(10, 0))
            tips = ctk.CTkFrame(hero, fg_color=C.CARD, corner_radius=12)
            tips.grid(row=0, column=2, rowspan=3, sticky="ns", padx=22, pady=22)
            for title_key, text_key in (("info_pause_t", "info_pause"), ("info_clean_t", "info_clean")):
                ctk.CTkLabel(tips, text=t(title_key), font=F(13, "bold"), text_color=C.TEXT, anchor="w"
                             ).pack(anchor="w", padx=16, pady=(14, 0))
                ctk.CTkLabel(tips, text=t(text_key), font=F(12), text_color=C.TEXT_2, anchor="w", justify="left",
                             wraplength=250).pack(anchor="w", padx=16)
            ctk.CTkFrame(tips, fg_color="transparent", height=10).pack()

            # queue
            qcard = ctk.CTkFrame(body, fg_color=C.PANEL, corner_radius=18, border_width=1, border_color=C.BORDER)
            qcard.grid(row=1, column=0, sticky="nsew", padx=(0, 18))
            qcard.grid_columnconfigure(0, weight=1)
            qcard.grid_rowconfigure(1, weight=1)
            qhead = ctk.CTkFrame(qcard, fg_color="transparent")
            qhead.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
            self.queue_label = ctk.CTkLabel(qhead, text="", font=F(13), text_color=C.TEXT_3)
            self.queue_label.pack(side="left")
            self.clear_btn = ctk.CTkButton(qhead, text=t("clear_finished"), height=32, width=110,
                                           fg_color="transparent", hover_color=C.CARD, text_color=C.TEXT_2,
                                           text_color_disabled=C.BORDER_HI, font=F(12), command=self.clear_finished)
            self.clear_btn.pack(side="right")
            ctk.CTkButton(qhead, text=t("add_folder"), height=34, width=120, corner_radius=8, fg_color=C.CARD,
                          hover_color=C.CARD_HI, text_color=C.TEXT, font=F(13), command=self.add_folder_dialog
                          ).pack(side="right", padx=(0, 8))
            ctk.CTkButton(qhead, text="+  " + t("add_files"), height=34, width=130, corner_radius=8,
                          fg_color=C.PRIMARY_SOFT, hover_color="#99f6e4", text_color=C.PRIMARY_HOVER,
                          font=F(13, "bold"), command=self.add_files_dialog).pack(side="right", padx=(0, 8))

            self.list_host = ctk.CTkFrame(qcard, fg_color="transparent")
            self.list_host.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 12))
            self.list_host.grid_columnconfigure(0, weight=1)
            self.list_host.grid_rowconfigure(0, weight=1)
            self.dropzone = ctk.CTkFrame(self.list_host, fg_color=C.BG, border_width=2, border_color=C.BORDER_HI,
                                         corner_radius=14)
            dz_inner = ctk.CTkFrame(self.dropzone, fg_color="transparent")
            dz_inner.place(relx=0.5, rely=0.5, anchor="center")
            ctk.CTkLabel(dz_inner, text="🎞", font=F(38), text_color=C.PRIMARY).pack()
            ctk.CTkLabel(dz_inner, text=t("drop_title"), font=F(16, "bold"), text_color=C.TEXT).pack(pady=(6, 2))
            ctk.CTkLabel(dz_inner, text=t("drop_sub"), font=F(12), text_color=C.TEXT_3).pack()
            self.dz_inner = dz_inner
            self.scroll = ctk.CTkScrollableFrame(self.list_host, fg_color="transparent",
                                                 scrollbar_button_color=C.BORDER_HI,
                                                 scrollbar_button_hover_color=C.TEXT_3)
            self.scroll.grid_columnconfigure(0, weight=1)

            # settings
            side = ctk.CTkFrame(body, fg_color=C.PANEL, corner_radius=18, border_width=1, border_color=C.BORDER,
                                width=320)
            side.grid(row=1, column=1, sticky="nsew")
            side.grid_columnconfigure(0, weight=1)
            pad = {"padx": 20}

            def section(text, row, top=16):
                ctk.CTkLabel(side, text=text, font=F(12, "bold"), text_color=C.TEXT_2, anchor="w"
                             ).grid(row=row, column=0, sticky="ew", pady=(top, 6), **pad)

            entry_style = dict(corner_radius=8, fg_color=C.BG, border_color=C.BORDER_HI, text_color=C.TEXT,
                               border_width=1)
            section(t("sec_save"), 0, 20)
            self.save_mode = ctk.CTkSegmentedButton(
                side, values=[t("save_next"), t("save_custom")], height=36, font=F(12),
                fg_color=C.CARD, selected_color=C.PANEL, selected_hover_color=C.PANEL,
                unselected_color=C.CARD, unselected_hover_color=C.CARD_HI, text_color=C.TEXT,
                command=self.on_save_mode)
            self.save_mode.set(t("save_custom") if self.save_custom else t("save_next"))
            self.save_mode.grid(row=1, column=0, sticky="ew", **pad)
            folder_row = ctk.CTkFrame(side, fg_color="transparent")
            self.folder_row = folder_row
            if self.save_custom:
                folder_row.grid(row=2, column=0, sticky="ew", pady=(8, 0), **pad)
            folder_row.grid_columnconfigure(0, weight=1)
            self.folder_entry = ctk.CTkEntry(folder_row, textvariable=self.folder_var, height=36, font=F(12),
                                             placeholder_text=t("choose_folder_ph"), **entry_style)
            self.folder_entry.grid(row=0, column=0, sticky="ew")
            self.folder_entry.bind("<FocusOut>", lambda _e: self.settings_changed())
            ctk.CTkButton(folder_row, text="…", width=40, height=36, corner_radius=8, fg_color=C.CARD,
                          hover_color=C.CARD_HI, text_color=C.TEXT, font=F(14), command=self.choose_folder
                          ).grid(row=0, column=1, padx=(8, 0))

            section(t("sec_pattern"), 3)
            pe = ctk.CTkEntry(side, textvariable=self.pattern_var, height=38, font=F(14), **entry_style)
            pe.grid(row=4, column=0, sticky="ew", **pad)
            pe.bind("<KeyRelease>", lambda _e: self.settings_changed())
            self.pattern_hint = ctk.CTkLabel(side, text="", font=F(12), text_color=C.TEXT_3, anchor="w",
                                             justify="left", wraplength=275)
            self.pattern_hint.grid(row=5, column=0, sticky="ew", pady=(6, 0), **pad)

            section(t("sec_extra"), 6)
            ee = ctk.CTkEntry(side, textvariable=self.extra_var, height=36, font=F(12),
                              placeholder_text=t("extra_ph"), **entry_style)
            ee.grid(row=7, column=0, sticky="ew", pady=(0, 20), **pad)
            ee.bind("<FocusOut>", lambda _e: self.settings_changed())

            self.register_drop(self)
            self.register_drop(self.list_host)
            self.register_drop(self.dropzone)
            for w in self.dz_inner.winfo_children():
                self.register_drop(w)
            self.register_drop(self.scroll)
            try:
                self.register_drop(self.scroll._parent_canvas)
            except Exception:
                pass

        # ------------------------------------------------------------------ drag and drop
        def register_drop(self, widget):
            if not self.dnd_ok:
                return
            try:
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self.on_drop)
            except Exception:
                pass

        def on_drop(self, event):
            try:
                paths = [Path(p) for p in self.tk.splitlist(event.data)]
            except Exception:
                paths = []
            self.add_paths(paths)
            return getattr(event, "action", None)

        # ------------------------------------------------------------------ adding jobs
        def add_files_dialog(self):
            exts = " ".join(f"*{e}" for e in sorted(VIDEO_EXTS))
            files = filedialog.askopenfilenames(parent=self, title=t("fd_add_videos"),
                                                filetypes=[(t("fd_videos"), exts), (t("fd_all"), "*.*")])
            self.add_paths([Path(f) for f in files])

        def add_folder_dialog(self):
            d = filedialog.askdirectory(parent=self, title=t("fd_add_folder"))
            if d:
                self.add_paths([Path(d)])

        def add_paths(self, paths):
            found = []
            for p in paths:
                if p.is_dir():
                    found += sorted(x for x in p.iterdir() if x.is_file() and x.suffix.lower() in VIDEO_EXTS
                                    and ".partial." not in x.name)
                elif p.is_file() and p.suffix.lower() in VIDEO_EXTS:
                    found.append(p)
            existing = {os.path.normcase(str(Path(j.input).resolve())) for j in self.jobs
                        if j.status in ("queued", "running", "paused")}
            added = 0
            for f in found:
                key = os.path.normcase(str(f.resolve()))
                if key in existing:
                    continue
                existing.add(key)
                self.jobs.append(Job(input=str(f.resolve())))
                added += 1
            if paths and not found:
                messagebox.showwarning(APP_NAME, t("dlg_no_videos"), parent=self)
            if added:
                self.refresh_outputs()
                self.save_queue()
                self.render_jobs()
                self.update_footer()

        # ------------------------------------------------------------------ settings
        def current_folder(self) -> str | None:
            if self.save_custom:
                f = self.folder_var.get().strip()
                return f or None
            return None

        def on_save_mode(self, value):
            self.save_custom = value == t("save_custom")
            self.show_folder_row()
            self.settings_changed()

        def show_folder_row(self):
            if self.save_custom:
                self.folder_row.grid(row=2, column=0, sticky="ew", pady=(8, 0), padx=20)
            else:
                self.folder_row.grid_forget()

        def choose_folder(self):
            d = filedialog.askdirectory(parent=self, title=t("fd_save_to"))
            if d:
                self.folder_var.set(d)
                self.save_custom = True
                self.save_mode.set(t("save_custom"))
                self.show_folder_row()
                self.settings_changed()

        def settings_changed(self):
            self.settings.update(model=self.model_var.get(), pattern=self.pattern_var.get(),
                                 folder=self.folder_var.get().strip() if self.save_custom else "",
                                 extra=self.extra_var.get())
            write_json(SETTINGS_FILE, self.settings)
            self.refresh_outputs()
            self.update_rows()
            self.update_footer()

        def refresh_outputs(self):
            pattern = self.pattern_var.get()
            folder = self.current_folder()
            for j in self.jobs:
                if j.status == "queued" and not j.started_once:
                    j.output = str(output_for(Path(j.input), pattern, folder))
            example = output_for(Path("demo.mp4"), pattern, None).name
            text = t("pattern_hint", example=example)
            if "{original}" not in pattern:
                text += "\n" + t("pattern_warn")
            self.pattern_hint.configure(text=text)

        # ------------------------------------------------------------------ list rendering
        def render_jobs(self):
            ids = [j.id for j in self.jobs]
            for jid in list(self.rows):
                if jid not in ids:
                    self.rows.pop(jid).destroy()
            for i, j in enumerate(self.jobs):
                row = self.rows.get(j.id)
                if row is None:
                    row = JobRow(self.scroll, self, j)
                    self.rows[j.id] = row
                    self.register_drop(row)
                row.grid(row=i, column=0, sticky="ew", padx=(10, 6), pady=(10 if i == 0 else 4, 4))
            if self.jobs:
                self.dropzone.grid_forget()
                self.scroll.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
            else:
                self.scroll.grid_forget()
                self.dropzone.grid(row=0, column=0, sticky="nsew", padx=18, pady=18)
            self.update_rows()

        def update_rows(self):
            for j in self.jobs:
                row = self.rows.get(j.id)
                if row:
                    row.update_view()
            n_wait = sum(j.status in ("queued", "paused") for j in self.jobs)
            n_done = sum(j.status == "done" for j in self.jobs)
            parts = [t("q_files", n=len(self.jobs))] if self.jobs else []
            if n_wait:
                parts.append(t("q_waiting", n=n_wait))
            if n_done:
                parts.append(t("q_done", n=n_done))
            self.queue_label.configure(text="  ·  ".join(parts))
            self.clear_btn.configure(state="normal" if any(j.status in ("done", "failed") for j in self.jobs)
                                     else "disabled")

        def remove_job(self, job: Job):
            if job.status == "running":
                return
            if job.status == "paused" or (job.work_dir.exists() and any(job.work_dir.iterdir())):
                if not messagebox.askyesno(APP_NAME, t("dlg_remove", name=Path(job.input).name), parent=self):
                    return
            cleanup_job_files(job.work_dir, Path(job.output) if job.output and job.status != "done" else None,
                              job.log_path)
            self.jobs.remove(job)
            self.save_queue()
            self.render_jobs()
            self.update_footer()

        def clear_finished(self):
            for j in [j for j in self.jobs if j.status in ("done", "failed")]:
                if j.status == "failed":
                    cleanup_job_files(j.work_dir, Path(j.output) if j.output else None, j.log_path)
                self.jobs.remove(j)
            self.save_queue()
            self.render_jobs()
            self.update_footer()

        def save_queue(self):
            write_json(QUEUE_FILE, [asdict(j) for j in self.jobs])

        def open_folder(self, path: Path):
            try:
                if os.name == "nt":
                    if path.exists():
                        subprocess.Popen(["explorer", "/select,", str(path)])
                    else:
                        os.startfile(str(path.parent))
                else:
                    subprocess.Popen(["xdg-open", str(path.parent)])
            except Exception:
                pass

        def show_log(self, job: Job):
            if job.log_path.exists():
                try:
                    if os.name == "nt":
                        os.startfile(str(job.log_path))
                    else:
                        subprocess.Popen(["xdg-open", str(job.log_path)])
                except Exception:
                    pass
            else:
                messagebox.showinfo(APP_NAME, job.message or t("dlg_no_log"), parent=self)

        # ------------------------------------------------------------------ system check
        def check_summary_text(self) -> str:
            if self.check_running:
                return t("chk_sum_running")
            if not self.check_results:
                return t("chk_sum_intro")
            failed = [k for k, _ in CHECKS if not self.check_results.get(k, (False,))[0] and k not in WARNING_ONLY]
            warn = [k for k in WARNING_ONLY if k in self.check_results and not self.check_results[k][0]]
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(self.check_time)) if self.check_time else ""
            if failed:
                return t("chk_sum_fail", n=len(failed), when=when)
            if warn:
                return t("chk_sum_warn", when=when)
            return t("chk_sum_ok", when=when)

        def update_check_button(self):
            if self.check_running:
                self.check_btn.configure(text="◌  " + t("sys_checking"), text_color=C.TEXT_2)
                return
            if not self.check_results:
                self.check_btn.configure(text="●  " + t("sys_check"), text_color=C.TEXT_2)
                return
            failed = any(not self.check_results.get(k, (False,))[0] for k, _ in CHECKS if k not in WARNING_ONLY)
            warn = any(not self.check_results.get(k, (True,))[0] for k in WARNING_ONLY)
            if failed:
                self.check_btn.configure(text="●  " + t("sys_problems"), text_color=C.ERR)
            else:
                self.check_btn.configure(text="●  " + t("sys_ready"), text_color=C.WARN if warn else C.OK)

        def open_check_dialog(self):
            if self.check_dialog is not None:
                try:
                    if self.check_dialog.winfo_exists():
                        self.check_dialog.focus()
                        return
                except Exception:
                    pass
            self.check_dialog = SystemCheckDialog(self)
            if not self.check_results and not self.check_running:
                self.run_system_check()

        def run_system_check(self):
            if self.check_running:
                return
            self.check_running = True
            self.check_results = {}
            self.check_current = CHECKS[0][0]
            self.update_check_button()
            self.refresh_check_dialog()

            def work():
                try:
                    proc = start_worker(["--syscheck"], gui=True)

                    def on_line(line):
                        if line.startswith("@@LADA "):
                            try:
                                self.events.put(("check", json.loads(line[7:])))
                            except ValueError:
                                pass

                    split_stream(proc.stdout, on_line)
                    proc.wait()
                except Exception as e:
                    self.events.put(("check", {"kind": "check_error", "message": str(e)}))
                self.events.put(("check", {"kind": "check_done"}))

            threading.Thread(target=work, daemon=True).start()

        def refresh_check_dialog(self):
            if self.check_dialog is not None:
                try:
                    if self.check_dialog.winfo_exists():
                        self.check_dialog.refresh()
                except Exception:
                    pass

        def handle_check_event(self, data):
            kind = data.get("kind")
            if kind == "check_start":
                self.check_current = data.get("key", "")
            elif kind == "check":
                self.check_results[data["key"]] = (bool(data["ok"]), str(data.get("detail", "")))
            elif kind == "check_error":
                for k, _ in CHECKS:
                    self.check_results.setdefault(k, (False, data.get("message", "")))
            elif kind == "check_done":
                if self.check_running:
                    for k, _ in CHECKS:
                        self.check_results.setdefault(k, (False, t("chk_did_not_run")))
                    self.check_running = False
                    self.check_time = time.time()
                    write_json(CHECK_FILE, {"time": self.check_time,
                                            "results": {k: list(v) for k, v in self.check_results.items()}})
            self.update_check_button()
            self.refresh_check_dialog()

        def system_blocking(self) -> bool:
            if not self.check_results or self.check_running:
                return False
            return any(not self.check_results.get(k, (False,))[0] for k, _ in CHECKS if k not in WARNING_ONLY)

        # ------------------------------------------------------------------ run / pause
        def pending_jobs(self):
            return [j for j in self.jobs if j.status in ("paused", "queued")]

        def offer_resume(self):
            paused = [j for j in self.jobs if j.status == "paused"]
            if not paused or self.processing:
                return
            names = "\n".join(f"  • {Path(j.input).name}  ({j.percent:.0f}%)" for j in paused[:6])
            if messagebox.askyesno(APP_NAME, t("dlg_offer_resume", names=names), parent=self):
                self.start_processing()

        def on_run_button(self):
            if self.processing:
                self.pause()
            else:
                self.start_processing()

        def start_processing(self):
            if self.processing:
                return
            for j in self.jobs:
                j.held = False
            if not self.pending_jobs():
                if not self.jobs:
                    self.add_files_dialog()
                return
            if self.system_blocking():
                if not messagebox.askyesno(APP_NAME, t("dlg_sys_fail"), parent=self):
                    self.open_check_dialog()
                    return
            self.processing = True
            self.pause_requested = False
            self.next_job()

        def next_job(self):
            if not self.processing:
                return
            pending = [j for j in self.jobs if j.status == "paused" and not getattr(j, "held", False)] + \
                      [j for j in self.jobs if j.status == "queued" and not getattr(j, "held", False)]
            if not pending:
                self.processing = False
                self.finish_all()
                return
            self.launch(pending[0])

        def _hold(self, job: Job, message: str):
            """Skip a job that cannot start right now (its input file or output folder is
            missing) without failing it: it keeps its status and saved progress, and the next
            Start / Resume tries it again."""
            job.held = True  # not a dataclass field, so it is not saved to the queue
            job.message = message
            self.save_queue()
            self.update_rows()
            self.update_footer()
            self.after(10, self.next_job)

        def retry_job(self, job: Job):
            """Put a failed job back in the queue: resumable from its saved progress when it has
            any, else from the start; then start processing."""
            if job.status != "failed":
                return
            saved = job.started_once and job.work_dir.exists() and any(job.work_dir.iterdir())
            job.status = "paused" if saved else "queued"
            if not saved:
                job.percent = 0.0
            job.message = ""
            job.held = False
            self.save_queue()
            self.update_rows()
            self.update_footer()
            if not self.processing:
                self.start_processing()

        def _fail(self, job: Job, message: str, stop: bool = False):
            job.status, job.message = "failed", message
            if stop:
                self.processing = False
            self.save_queue()
            self.update_rows()
            self.update_footer()
            if not stop:
                self.after(10, self.next_job)

        def launch(self, job: Job, fresh: bool = False):
            if not job.started_once:
                job.model = self.model_var.get()
                job.extra = self.extra_var.get().split() if self.extra_var.get().strip() else []
                if not job.output:
                    job.output = str(output_for(Path(job.input), self.pattern_var.get(), self.current_folder()))
                job.started_once = True
            inp, out = Path(job.input), Path(job.output)
            if not inp.exists():
                return self._hold(job, t("msg_input_missing", p=inp))
            try:
                out.parent.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                return self._hold(job, t("msg_outdir_fail", e=e))
            resuming = job.status == "paused" and not fresh
            job.work_dir.mkdir(parents=True, exist_ok=True)
            job.status = "running"
            job.message = t("msg_resuming") if resuming else t("msg_starting")
            if not resuming:
                job.percent = 0.0
            self.current = job
            self.parser = OutputParser()
            self.parser.percent = job.percent
            self.parser.carried = resuming
            self.job_started_at = time.monotonic()
            self.log_file = open(job.log_path, "a", encoding="utf-8", errors="replace")
            self.log_file.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')}  "
                                f"{'resume' if resuming else 'start'} =====\n")
            args = job_command(inp, out, job.model or DEFAULT_MODEL, job.work_dir, list(job.extra))
            try:
                self.proc = start_worker(args, gui=True)
            except Exception as e:
                self.current = None
                return self._fail(job, t("msg_worker_fail", e=e), stop=True)
            proc, jid = self.proc, job.id

            def reader():
                split_stream(proc.stdout, lambda line: self.events.put(("line", jid, line)))
                proc.wait()
                self.events.put(("exit", jid, proc.returncode))

            threading.Thread(target=reader, daemon=True).start()
            self.save_queue()
            self.update_rows()
            self.update_footer()

        def pause(self):
            if not self.processing:
                return
            self.pause_requested = True
            self.processing = False
            if self.proc is not None:
                threading.Thread(target=kill_tree, args=(self.proc,), daemon=True).start()
            self.update_footer()

        def pause_and_exit(self):
            if self.proc is not None and self.proc.poll() is None:
                self.quit_after_pause = True
                self.pause()
            else:
                self.shutdown()

        def on_close(self):
            if self.proc is not None and self.proc.poll() is None:
                if messagebox.askyesno(APP_NAME, t("dlg_close"), parent=self):
                    self.pause_and_exit()
                return
            self.shutdown()

        def shutdown(self):
            if self.current is not None and self.current.status == "running":
                self.current.status = "paused"
            self.save_queue()
            self.destroy()

        # ------------------------------------------------------------------ worker events
        def poll(self):
            try:
                for _ in range(500):
                    ev = self.events.get_nowait()
                    if ev[0] == "line":
                        self.on_worker_line(ev[1], ev[2])
                    elif ev[0] == "exit":
                        self.on_worker_exit(ev[1], ev[2])
                    elif ev[0] == "check":
                        self.handle_check_event(ev[1])
            except queue.Empty:
                pass
            except tk.TclError:
                return
            self.after(80, self.poll)

        def on_worker_line(self, jid, line):
            job = self.current
            if job is None or job.id != jid or self.parser is None:
                return
            kind, _ = self.parser.feed(line)
            if self.log_file and not line.startswith("@@LADA") and line.strip() and "%|" not in line:
                self.log_file.write(line + "\n")
            if kind == "progress":
                job.percent = self.parser.percent
                left = fmt_seconds(self.parser.left)
                job.message = self.parser.stage_text(t) + (("   ·   " + t("left", t=left)) if left else "")
                row = self.rows.get(job.id)
                if row:
                    row.update_view()
                self.update_footer()

        def on_worker_exit(self, jid, code):
            job = self.current
            if job is None or job.id != jid:
                return
            if self.log_file:
                self.log_file.write(f"===== exit code {code} =====\n")
                self.log_file.close()
                self.log_file = None
            self.proc = None
            self.current = None
            parser = self.parser
            out = Path(job.output)

            if self.pause_requested:
                job.status = "paused"
                job.message = t("msg_paused")
                self.pause_requested = False
                self.save_queue()
                self.update_rows()
                self.update_footer()
                if self.quit_after_pause:
                    self.shutdown()
                return

            if code == 0:
                part = partial_path(out)
                try:
                    if part.exists():
                        os.replace(part, out)
                except OSError as e:
                    job.status, job.message = "failed", t("msg_rename_fail", e=e)
                else:
                    job.status, job.percent = "done", 100.0
                    took = fmt_seconds(time.monotonic() - self.job_started_at)
                    job.message = t("msg_finished_in", t=took) if took else t("msg_finished")
                    cleanup_job_files(job.work_dir, out, job.log_path)
            elif parser is not None and parser.mismatch_dir is not None:
                if messagebox.askyesno(APP_NAME, t("dlg_mismatch", name=Path(job.input).name), parent=self):
                    remove_tree(job.work_dir)
                    if parser.mismatch_dir:
                        remove_tree(Path(parser.mismatch_dir))
                    job.percent = 0.0
                    self.launch(job, fresh=True)
                    return
                job.status, job.message = "failed", t("msg_mismatch_kept")
            else:
                job.status = "failed"
                job.message = parser.error_summary() if parser else t("msg_exit_code", c=code)
            self.save_queue()
            self.update_rows()
            self.update_footer()
            self.after(200, self.next_job)

        def finish_all(self):
            if not any(j.status in ("paused", "queued", "running") for j in self.jobs):
                keep = {j.id for j in self.jobs if j.status == "failed"}
                for d in WORK.glob("*"):
                    if d.name not in keep and not d.name.startswith("cli-"):
                        remove_tree(d)
            self.save_queue()
            self.update_footer()
            if any(j.status in ("done", "failed") for j in self.jobs):
                self.bell()

        # ------------------------------------------------------------------ footer
        def update_footer(self):
            running = self.proc is not None and self.proc.poll() is None
            job = self.current
            paused = [j for j in self.jobs if j.status == "paused"]
            queued = [j for j in self.jobs if j.status == "queued"]
            primary = dict(fg_color=C.PRIMARY, hover_color=C.PRIMARY_HOVER, text_color="#ffffff")

            if self.pause_requested and running:
                self.run_btn.configure(text=t("btn_pausing"), state="disabled", fg_color=C.CARD_HI)
                self.status_title.configure(text=t("ft_pausing"))
                self.status_detail.configure(text=t("ft_pausing_sub"))
            elif self.processing and job is not None:
                self.run_btn.configure(text=t("btn_pause"), state="normal", fg_color=C.PAUSE,
                                       hover_color="#d97706", text_color="#ffffff")
                session = [j for j in self.jobs if j.started_once or j.status in ("queued", "paused", "running")]
                idx = session.index(job) + 1 if job in session else 1
                total = len(session)
                title = t("ft_restoring", name=Path(job.input).name)
                if len(paused) + len(queued) > 0:
                    title += t("ft_of", i=idx, n=total)
                self.status_title.configure(text=title)
                self.status_detail.configure(text=job.message or t("ft_working"))
                self.status_pct.configure(text=f"{job.percent:.0f}%")
                self.main_bar.configure(progress_color=C.PRIMARY)
                self.main_bar.set(job.percent / 100.0)
            else:
                self.status_pct.configure(text="")
                if paused:
                    self.run_btn.configure(text=t("btn_resume"), state="normal", **primary)
                    j = paused[0]
                    self.status_title.configure(text=t("ft_paused", n=len(paused)))
                    self.status_detail.configure(text=t("ft_paused_sub", name=Path(j.input).name,
                                                        p=f"{j.percent:.0f}"))
                    self.main_bar.configure(progress_color=C.PAUSE)
                    self.main_bar.set(j.percent / 100.0)
                elif queued:
                    self.run_btn.configure(text=t("btn_start"), state="normal", **primary)
                    self.status_title.configure(text=t("ft_ready", n=len(queued)))
                    self.status_detail.configure(text=t("ft_ready_sub", m=self.model_var.get()))
                    self.main_bar.configure(progress_color=C.PRIMARY)
                    self.main_bar.set(0)
                else:
                    self.run_btn.configure(text=t("btn_start"), state="normal" if self.jobs else "disabled",
                                           **primary)
                    done = sum(j.status == "done" for j in self.jobs)
                    failed = sum(j.status == "failed" for j in self.jobs)
                    if done or failed:
                        self.status_title.configure(text=t("ft_all_done") + (t("ft_failed_n", n=failed) if failed else ""))
                        self.status_detail.configure(text=t("ft_done_sub", n=done))
                        self.main_bar.configure(progress_color=C.OK if done else C.ERR)
                        self.main_bar.set(1 if done else 0)
                    else:
                        self.status_title.configure(text=t("ft_idle"))
                        self.status_detail.configure(text=t("ft_idle_sub"))
                        self.main_bar.set(0)
            self.quit_btn.configure(state="normal" if running and not self.pause_requested else "disabled")
            self.update_rows()

    app = StudioApp()
    app.mainloop()
    try:
        if lock_handle:
            lock_handle.close()
    except Exception:
        pass
    return 0


# =========================================================================== entry
def main() -> int:
    argv = sys.argv[1:]
    mode = argv[0].lower() if argv else "gui"
    if mode == "gui":
        return gui_main()
    if mode == "cli":
        return cli_main(argv[1:])
    return cli_main(argv)


if __name__ == "__main__":
    sys.exit(main())
