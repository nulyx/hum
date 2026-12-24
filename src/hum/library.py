"""Bilgisayardaki ses dosyaları: bulma, etiket okuma/yazma, kütüphaneye ekleme."""

from __future__ import annotations

import os
import re
from pathlib import Path

import mutagen
from mutagen.id3 import TIT2, TPE1

from .db import Database
from .titles import split_title

AUDIO_SUFFIXES = {
    ".aac", ".aif", ".aiff", ".alac", ".ape", ".flac", ".m4a", ".m4b", ".mka", ".mp3",
    ".mp4", ".oga", ".ogg", ".opus", ".wav", ".webm", ".wma", ".wv",
}  # fmt: skip

_TRACK_NUMBER = re.compile(r"^\d{1,3}\s*[.\-_)]\s+")


def find_audio(path: Path) -> list[Path]:
    """Dosyanın kendisi ya da klasördeki (alt klasörler dahil) ses dosyaları."""
    if path.is_file():
        return [path] if path.suffix.lower() in AUDIO_SUFFIXES else []
    found = []
    for folder, subfolders, names in os.walk(path):
        subfolders[:] = sorted(name for name in subfolders if not name.startswith("."))
        for name in sorted(names):
            if not name.startswith(".") and Path(name).suffix.lower() in AUDIO_SUFFIXES:
                found.append(Path(folder, name))
    return found


def read_tags(path: Path) -> tuple[str, str, float | None]:
    """(başlık, sanatçı, süre). Etiket yoksa dosya adından tahmin eder."""
    title = artist = ""
    duration = None
    try:
        audio = mutagen.File(path, easy=True)
    except Exception:  # bozuk dosyalarda mutagen çok çeşitli hatalar verebiliyor
        audio = None
    if audio is not None:
        duration = getattr(audio.info, "length", None) or None
        title = _first(audio, "title", "TIT2")
        artist = _first(audio, "artist", "TPE1")
    if not title:
        guessed_artist, title = split_title(_TRACK_NUMBER.sub("", path.stem))
        artist = artist or guessed_artist
    return title, artist, duration


def _first(audio: mutagen.FileType, *keys: str) -> str:
    for key in keys:
        try:
            value = audio.get(key)
        except (KeyError, ValueError):
            continue
        if value:
            return str(value[0]).strip()
    return ""


def write_tags(path: Path, title: str, artist: str) -> bool:
    """Etiketleri dosyaya yazar. Biçim desteklemiyorsa ya da yazılamıyorsa False."""
    try:
        audio = mutagen.File(path, easy=True)
        if audio is None:
            return False
        if audio.tags is None:
            audio.add_tags()
        if hasattr(audio.tags, "getall"):  # WAV ve AIFF ham ID3 kullanır
            audio.tags.setall("TIT2", [TIT2(encoding=3, text=title)])
            audio.tags.setall("TPE1", [TPE1(encoding=3, text=artist)])
        else:
            audio["title"] = title
            audio["artist"] = artist
        audio.save()
        return True
    except Exception:
        return False


def import_files(db: Database, paths: list[Path], playlist_id: int | None = None) -> tuple[int, int]:
    """Dosyaları kopyalamadan, bulundukları yerden ekler. (yeni, zaten olan) döndürür."""
    new = 0
    for path in paths:
        path = path.resolve()
        existing = db.track_by_path(path)
        if existing:
            track_id = existing.id
        else:
            title, artist, duration = read_tags(path)
            track_id = db.add_track(title, artist, duration, path)
            new += 1
        if playlist_id is not None:
            db.add_to_playlist(playlist_id, track_id)
    return new, len(paths) - new
