"""Playlists as m3u files, which most other players can read and write."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit
from urllib.request import url2pathname

from . import links
from .db import Track

SUFFIXES = {".m3u", ".m3u8"}

_INFO = re.compile(r"#EXTINF:\s*(-?\d+(?:\.\d+)?)?[^,]*,(.*)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Entry:
    """A file on this computer or a YouTube video; exactly one of path and youtube_id is set."""

    path: Path | None = None
    youtube_id: str | None = None
    title: str = ""
    duration: float | None = None


def _text(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", "replace")  # .m3u files of old players


def _local(line: str, folder: Path) -> Path:
    if line.lower().startswith("file:"):
        parts = urlsplit(line)
        return Path(url2pathname(parts.path))
    path = folder / line
    if os.name != "nt" and "\\" in line and not path.exists():  # written on Windows
        path = folder / PureWindowsPath(line).as_posix()
    return path


def read(path: Path) -> tuple[str, list[Entry], int]:
    """(name, entries, how many addresses were skipped because they are not on YouTube)."""
    name, entries, skipped = path.stem, [], 0
    title, duration = "", None
    for line in _text(path.read_bytes()).splitlines():
        line = line.strip()
        if match := _INFO.match(line):
            seconds = float(match[1] or 0)
            title, duration = match[2].strip(), seconds if seconds > 0 else None
        elif line.upper().startswith("#PLAYLIST:"):
            name = line[len("#PLAYLIST:") :].strip() or name
        elif line and not line.startswith("#"):
            if re.match(r"[a-z][a-z0-9+.-]+://", line, re.IGNORECASE) and not line.lower().startswith("file:"):
                query = links.parse(line)
                if query.kind is links.Kind.VIDEO:
                    entries.append(Entry(youtube_id=query.value, title=title, duration=duration))
                else:
                    skipped += 1
            else:
                entries.append(Entry(path=_local(line, folder=path.parent), title=title, duration=duration))
            title, duration = "", None
    return name, entries, skipped


def write(path: Path, name: str, tracks: Iterable[Track]) -> int:
    """Write the tracks to path and return how many there are.

    Files in or below the folder of the m3u file are written relative to it, so the
    folder can be moved. A song without a file is written as its YouTube address.
    """
    lines = ["#EXTM3U", f"#PLAYLIST:{_one_line(name)}"]
    number = 0
    for track in tracks:
        if track.path and Path(track.path).exists():
            address = track.path
            if Path(track.path).is_relative_to(path.parent):
                address = str(Path(track.path).relative_to(path.parent))
                if address.startswith("#"):  # would be read as a comment
                    address = os.path.join(".", address)
        elif track.youtube_id:
            address = f"https://www.youtube.com/watch?v={track.youtube_id}"
        else:
            continue
        if "\n" in address or "\r" in address:
            continue  # the format has no way to write such a name
        lines += [f"#EXTINF:{round(track.duration or -1)},{_one_line(track.label)}", address]
        number += 1
    # first a new file, so that a full disk does not destroy an earlier export
    temporary = path.with_name(path.name + ".part")
    try:
        temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return number


def _one_line(text: str) -> str:
    return " ".join(text.split())
