"""Folders used by the app, and file name helpers."""

from __future__ import annotations

import re
from pathlib import Path

from platformdirs import user_cache_path, user_data_path, user_music_path

DATA_DIR = user_data_path("hum", appauthor=False)
CACHE_DIR = user_cache_path("hum", appauthor=False)
DB_PATH = DATA_DIR / "hum.db"
DEFAULT_MUSIC_DIR = user_music_path() / "hum"

_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10)}
_MAX_BYTES = 200  # most file systems allow 255 bytes; leaves room for a number and suffix


def safe_filename(name: str) -> str:
    """Make a file name (without suffix) that every file system accepts, such as the one of a USB stick."""
    name = re.sub(r"\s+", " ", _FORBIDDEN.sub("_", name))
    name = name.encode("utf-8")[:_MAX_BYTES].decode("utf-8", "ignore").strip(" .")
    if name.split(".")[0].upper() in _RESERVED:
        name = f"_{name}"
    return name or "untitled"


def unique_path(folder: Path, stem: str, suffix: str) -> Path:
    """Return a path not yet used in the folder: "name.opus", "name (2).opus"..."""
    path = folder / f"{stem}{suffix}"
    number = 2
    while path.exists():
        path = folder / f"{stem} ({number}){suffix}"
        number += 1
    return path


def display_path(path: Path | str) -> str:
    """Shorten the home folder to ~."""
    path = Path(path)
    try:
        return str(Path("~") / path.relative_to(Path.home()))
    except ValueError:
        return str(path)
