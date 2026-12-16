"""Filesystem locations for GUI state."""

from pathlib import Path

from lada_ltx import os_utils


def get_settings_path() -> Path:
    return os_utils.get_user_config_dir("lada_ltx") / "settings.json"
