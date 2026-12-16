from __future__ import annotations

__all__ = ["LadaLtxApp", "run_gui"]


def run_gui() -> None:
    from lada_ltx.gui.app import run_gui as _run_gui

    _run_gui()


def __getattr__(name: str):
    if name == "LadaLtxApp":
        from lada_ltx.gui.app import LadaLtxApp

        return LadaLtxApp
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
