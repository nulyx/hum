"""Pictures of the songs: the thumbnail of the video, or a cover from the file or its folder."""

from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING

import mutagen
from mutagen.flac import Picture

from . import youtube
from .db import Track
from .paths import CACHE_DIR

if TYPE_CHECKING:
    from PIL.Image import Image

SIZE = 640  # pixels, the longer side at most
FRONT = 3  # the type that ID3 and FLAC give to the front cover

_NAMES = ("cover", "folder", "front", "album", "albumart")
_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")


def embedded(path: Path) -> bytes | None:
    """The picture stored in an audio file."""
    try:
        audio = mutagen.File(path)
        if audio is None:
            return None
        pictures = list(getattr(audio, "pictures", []))  # FLAC
        tags = audio.tags
        if tags is not None:
            if hasattr(tags, "getall"):  # MP3, WAV, AIFF
                pictures += tags.getall("APIC")
            elif "covr" in tags:  # MP4
                return bytes(tags["covr"][0])
            elif "metadata_block_picture" in tags:  # Ogg, Opus
                pictures += [Picture(base64.b64decode(data)) for data in tags["metadata_block_picture"]]
    except Exception:  # mutagen raises all kinds of errors on broken files
        return None
    pictures = [picture for picture in pictures if picture.data]
    front = [picture for picture in pictures if picture.type == FRONT]
    return next((picture.data for picture in front + pictures), None)


def beside(path: Path) -> bytes | None:
    """A picture such as cover.jpg in the folder of the song."""
    try:
        files = {file.name.lower(): file for file in path.parent.iterdir()}
        for name in _NAMES:
            for suffix in _SUFFIXES:
                if file := files.get(name + suffix):
                    return file.read_bytes()
    except OSError:
        pass
    return None


def from_youtube(video_id: str, folder: Path = CACHE_DIR / "covers") -> bytes | None:
    """The thumbnail of the video; downloaded once and kept in the cache."""
    file = folder / f"{video_id}.jpg"
    try:
        return file.read_bytes()
    except OSError:
        pass
    try:
        data = youtube.thumbnail(video_id)
    except Exception:  # no connection: the cover in the file is used, if there is one
        return None
    try:
        folder.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    except OSError:
        pass
    return data


def load(track: Track) -> Image | None:
    """The picture of a track, not cropped. Reads files and waits for the network."""
    picture = _open(from_youtube(track.youtube_id)) if track.youtube_id else None
    if picture is None and track.path:
        path = Path(track.path)
        picture = _open(embedded(path) or beside(path))
    return picture


def _open(data: bytes | None) -> Image | None:
    from PIL import Image

    if not data:
        return None
    try:
        image = Image.open(BytesIO(data)).convert("RGB")
    except Exception:  # not a picture, or a broken one
        return None
    image.thumbnail((SIZE, SIZE))  # only makes it smaller, keeps the shape
    return image
