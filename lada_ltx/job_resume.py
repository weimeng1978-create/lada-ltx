"""Saved progress of LTX jobs ("pause and continue", ported from Lada-LTX 0.13.1).

An LTX job keeps its track plans and window latents in a folder next to the output (or in
the working directory), ``.<output stem>.lada-ltx-resume``. Stopping the job, closing Lada-LTX or
a crash leaves that folder in place; running the same job again (same input, output and
settings) skips the scan, encode and denoise work already saved and goes on from there.
The folder is removed once the job finishes. Changing only output settings (codec, quality,
LUT, sharpening, ...) keeps the saved work; changing the input, the restoration settings or
the Lada-LTX version asks before discarding it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Callable, Sequence, TypeVar

from lada_ltx import __version__

log = logging.getLogger(__name__)
FORMAT_VERSION = 1
T = TypeVar("T")

# The settings the saved track plans and latents depend on.
LATENT_SETTINGS = (
    "device", "fp16", "batch_size", "detection_model_name", "detection_score_threshold",
    "max_detection_gap", "min_detection_duration", "scene_detection", "restoration_model_name",
    "ltx_large_canvas", "ltx_window_hop", "ltx_seed", "ltx_fast", "ltx_model", "ltx_trial",
    "ltx_auto_split_percent", "vr_mode", "vr_projection", "retarget_high_fps",
)


class ResumeMismatchError(ValueError):
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        super().__init__(f"Saved progress no longer matches the input, settings or app version: {directory}")

    def discard(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)


def _write_json(path: Path, data) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=True, indent=1, default=str), encoding="utf-8")
    os.replace(temp, path)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None


def resume_directory(working_dir: Path | None, output: Path) -> Path:
    """Next to the output, or in the working directory with a short hash of the output path,
    since outputs of the same name in different folders would share it."""
    if working_dir is None:
        return output.parent / f".{output.stem}.lada-ltx-resume"
    output_key = hashlib.sha256(str(output.resolve()).encode()).hexdigest()[:8]
    return Path(working_dir) / f".{output.stem}.{output_key}.lada-ltx-resume"


def resume_directories(root: Path, output: Path) -> list[Path]:
    """Checkpoint folders in ``root`` that may belong to ``output`` or one of its auto-renamed names."""
    name = re.compile(rf"\.{re.escape(output.stem)}(?: \(\d+\))?(?:\.[0-9a-f]{{8}})?\.lada-ltx-resume")
    try:
        candidates = [path for path in Path(root).glob(".*.lada-ltx-resume") if name.fullmatch(path.name)]
    except OSError:
        return []
    return sorted(candidates, key=lambda path: (len(path.name), path.name))


def _file_identity(path) -> list:
    try:
        path = Path(path)
        stat = path.stat()
        return [path.name, stat.st_size, stat.st_mtime_ns]
    except (TypeError, OSError):
        return [str(path), None]


def _has_work(directory: Path) -> bool:
    ltx = directory / "ltx"
    return ltx.exists() and any(ltx.glob("*.pt"))


def job_inputs(config, source: Path, segments: Sequence | None, ltx_files=None) -> dict:
    """Everything the saved LTX work depends on, as plain JSON values."""
    stat = source.stat()
    models = {"detection": _file_identity(config.detection_model_path)}
    if ltx_files is not None:
        for part in ("transformer", "vae", "tuned_decoder"):
            value = getattr(ltx_files, part, None)
            models[part] = _file_identity(value) if isinstance(value, Path) else str(value)
    inputs = {
        "format": FORMAT_VERSION,
        "version": __version__,
        # The input by size and time, not path, so moving its folder keeps saved progress.
        "input": [stat.st_size, stat.st_mtime_ns],
        "settings": {key: getattr(config, key, None) for key in LATENT_SETTINGS},
        "models": models,
        "segments": [asdict(segment) for segment in segments] if segments else None,
    }
    return json.loads(json.dumps(inputs, default=str))


def _changed(saved: dict | None, current: dict, prefix: str = "") -> list[str]:
    if not isinstance(saved, dict):
        return ["unknown (saved by an older Lada-LTX)"]
    changes = []
    for key in sorted(saved.keys() | current.keys()):
        before, after = saved.get(key), current.get(key)
        if isinstance(before, dict) and isinstance(after, dict):
            changes += _changed(before, after, f"{prefix}{key}.")
        elif before != after:
            changes.append(f"{prefix}{key}: {before} -> {after}")
    return changes


class ResumeJob:
    """The saved progress of one output."""

    def __init__(self, config, source: Path, output: Path, segments: Sequence | None, ltx_files=None) -> None:
        self.root = resume_directory(config.working_dir, output)
        self.inputs = job_inputs(config, source, segments, ltx_files)
        self.fingerprint = hashlib.sha256(json.dumps(self.inputs, sort_keys=True).encode()).hexdigest()
        self.source = source.resolve()
        self.output = output.resolve()

    @property
    def ltx_directory(self) -> Path:
        return self.root / "ltx"

    def prepare(self) -> None:
        """Keep matching saved work; raise ``ResumeMismatchError`` rather than discard work
        saved for other inputs or settings (only the user may discard that)."""
        manifest = _read_json(self.root / "job.json")
        if manifest is not None and manifest.get("fingerprint") == self.fingerprint:
            if _has_work(self.root):
                log.info("Resuming saved progress for %s", self.output.name)
            self._write_manifest()
            return
        if _has_work(self.root):
            log.warning(
                "Saved progress for %s does not match this run; changed: %s",
                self.output.name, "; ".join(_changed(manifest and manifest.get("inputs"), self.inputs)),
            )
            raise ResumeMismatchError(self.root)
        if self.root.exists():
            shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)
        self._write_manifest()

    def _write_manifest(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        _write_json(self.root / "job.json", {
            "fingerprint": self.fingerprint, "input": str(self.source), "output": str(self.output),
            "inputs": self.inputs,
        })

    def finish(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def find_resume_output(working_dir: Path | None, source: Path, output: Path) -> Path | None:
    """The output a stopped job of ``source`` was writing when it may be ``output`` or one of
    its auto-renamed names, so the job continues into it instead of skipping or renaming."""
    source = source.resolve()
    for directory in resume_directories(working_dir or output.parent, output):
        manifest = _read_json(directory / "job.json")
        if manifest is None or not _has_work(directory) or Path(manifest.get("input", "")) != source:
            continue
        saved = output.parent / Path(manifest["output"]).name
        if saved.suffix.lower() == output.suffix.lower() and (
            resume_directory(working_dir, saved).resolve() == directory.resolve()
        ):
            return saved
    return None


def run_with_resume_prompt(run: Callable[[], T], ask: Callable[[ResumeMismatchError], bool]) -> T:
    """``run()``; when its saved progress no longer matches, ``ask`` whether to discard it and
    start over. A refusal keeps the progress and raises the mismatch."""
    while True:
        try:
            return run()
        except ResumeMismatchError as error:
            if not ask(error):
                raise
            error.discard()


def ask_in_terminal(error: ResumeMismatchError) -> bool:
    """The CLI's answer: asks on an interactive terminal, else keeps the saved progress."""
    if not sys.stdin or not sys.stdin.isatty():
        return False
    try:
        answer = input(
            f"Saved progress in {error.directory} no longer matches the input, settings or Lada-LTX version.\n"
            "Replace it and start over? [y/N] "
        )
    except EOFError:
        return False
    return answer.strip().lower() in {"y", "yes"}
