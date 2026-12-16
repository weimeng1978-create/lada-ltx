"""Lada-LTX Studio worker process.

Two modes, both started by ``ladaltx_studio.py`` with the bundled ``runtime/python.exe``:

    ladaltx_worker.py --syscheck          run the system checks, one JSON line per check
    ladaltx_worker.py <lada-ltx args...>  run ``lada-ltx_run.py`` unchanged with those args

In run mode the only addition is a read-only hook on the LTX progress object, so the GUI gets
machine-readable progress lines (``@@LADA {...}``) next to the normal console output.
If the hook cannot be installed the run goes on exactly as ``lada-ltx_run.py`` would.
"""
from __future__ import annotations

import json
import os
import runpy
import sys
import threading
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent
RUN_SCRIPT = BIN / "lada-ltx_run.py"
_LAST_EMIT = [0.0]


def emit(kind: str, **data) -> None:
    try:
        sys.stdout.write("@@LADA " + json.dumps({"kind": kind, **data}, default=str) + "\n")
        sys.stdout.flush()
    except Exception:
        pass


# --------------------------------------------------------------------------- system check
CHECKS = (
    ("ascii_path", "Install Path (must be ASCII-only)"),
    ("ffprobe", "FFprobe"),
    ("gpu", "GPU"),
    ("cuda", "GPU Runtime"),
    ("driver", "GPU Driver Version"),
    ("sysmem", "NVIDIA memory fallback setting"),
)


def syscheck() -> int:
    os.chdir(BIN)
    sys.path.insert(0, str(BIN))
    sys.path.insert(1, str(BIN / ".pydeps"))
    os.environ["PATH"] = str(BIN / "runtime" / "tools") + os.pathsep + os.environ.get("PATH", "")
    try:
        from lada_ltx import os_utils
        from lada_ltx.gui import system_checks as sc
    except Exception as e:  # pragma: no cover - only on a broken install
        for key, _ in CHECKS:
            emit("check", key=key, ok=False, detail=f"Could not load lada_ltx: {e}")
        return 1
    funcs = {
        "ascii_path": os_utils.check_ascii_install_path,
        "ffprobe": sc.check_ffprobe,
        "gpu": sc.check_gpu,
        "cuda": sc.check_cuda,
        "driver": os_utils.check_gpu_driver_version,
        "sysmem": os_utils.check_windows_nvidia_sysmem_fallback_policy,
    }
    for key, _label in CHECKS:
        emit("check_start", key=key)
        try:
            ok, detail = funcs[key]()
        except Exception as e:
            ok, detail = False, str(e)
        emit("check", key=key, ok=bool(ok), detail=str(detail))
    emit("check_done")
    return 0


# --------------------------------------------------------------------------- progress hook
def _install_progress_hook() -> None:
    try:
        from lada_ltx.ltx import restore as ltx_restore

        progress_cls = ltx_restore.Progress
        original_init = progress_cls.__init__
        original_speed_test = progress_cls.speed_test
        nested = threading.local()

        def speed_test(self):
            nested.active = True
            try:
                return original_speed_test(self)
            finally:
                nested.active = False

        def init(self, *args, **kwargs):
            if getattr(nested, "active", False):
                return original_init(self, *args, **kwargs)
            user_report = kwargs.get("report")

            def report(fraction, seconds_left, stage):
                now = time.monotonic()
                if now - _LAST_EMIT[0] >= 0.25 or fraction >= 1.0:
                    _LAST_EMIT[0] = now
                    st = None
                    if stage is not None:
                        st = {
                            "name": getattr(stage, "name", ""),
                            "number": getattr(stage, "number", 0),
                            "count": getattr(stage, "count", 0),
                            "fraction": getattr(stage, "fraction", 0.0),
                            "left": getattr(stage, "seconds_left", 0.0),
                        }
                    emit("progress", fraction=float(fraction), left=float(seconds_left or 0.0), stage=st)
                if user_report is not None:
                    user_report(fraction, seconds_left, stage)

            kwargs["report"] = report
            return original_init(self, *args, **kwargs)

        progress_cls.__init__ = init
        progress_cls.speed_test = speed_test
        emit("hook", ok=True)
    except Exception as e:
        emit("hook", ok=False, message=str(e))


def run(argv: list[str]) -> int:
    os.chdir(BIN)  # model_weights_dir() is CWD-relative
    original_run_module = runpy.run_module

    def run_module(name, *args, **kwargs):
        if name == "lada_ltx":
            _install_progress_hook()
            emit("started")
        return original_run_module(name, *args, **kwargs)

    runpy.run_module = run_module
    sys.argv = [str(RUN_SCRIPT), *argv]
    try:
        runpy.run_path(str(RUN_SCRIPT), run_name="__main__")
    except SystemExit as e:
        code = e.code
        if code is None:
            return 0
        if isinstance(code, int):
            return code
        print(code, file=sys.stderr)
        return 1
    return 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--syscheck":
        return syscheck()
    return run(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
