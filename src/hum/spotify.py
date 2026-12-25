"""Reads Spotify playlists and albums without an account and finds their songs on YouTube.

Spotify has a small page for every playlist, meant to be embedded in other sites. The
songs are in it as JSON, but never more than the first 100.
"""

from __future__ import annotations

import json
import queue
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from itertools import islice

from . import youtube
from .db import sort_text
from .youtube import DownloadFailed, Video

LIMIT = 100  # songs on the page
CANDIDATES = 6  # search results to choose from
WORKERS = 4

_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL)
_VERSION = re.compile(r"\s+-\s+.*\b(?:remaster(?:ed)?|version|mix|edit|mono|stereo)\b.*$", re.IGNORECASE)
_GUEST = re.compile(r"\s*[(\[](?:feat\.?|ft\.?|with)\s[^)\]]*[)\]]", re.IGNORECASE)
# a different recording, unless the song itself is called that
_OTHER = """live concert cover remix karaoke instrumental acoustic sped slowed nightcore 8d reaction tutorial
lesson loop hour hours mashup piano parody canlı konser akustik""".split()
_OTHER = {sort_text(word) for word in _OTHER}


@dataclass(frozen=True, slots=True)
class Song:
    title: str
    artist: str  # several are separated by commas
    duration: float | None = None

    @property
    def label(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title


def fetch(value: str) -> tuple[str, list[Song]]:
    """(name, songs). value is "playlist/<id>" or "album/<id>"."""
    page = youtube.read_page(f"https://open.spotify.com/embed/{value}")
    return parse(page.decode("utf-8", "replace"))


def parse(page: str) -> tuple[str, list[Song]]:
    found = _DATA.search(page)
    try:
        entity = json.loads(found[1])["props"]["pageProps"]["state"]["data"]["entity"]
        rows = entity["trackList"]
    except (TypeError, KeyError, ValueError):
        raise DownloadFailed("Spotify did not show this playlist. It may be private or no longer exist.") from None
    songs = []
    for row in rows:
        title, artist = _clean(row.get("title")), _clean(row.get("subtitle"))
        if title:
            songs.append(Song(title, artist, (row.get("duration") or 0) / 1000 or None))
    return _clean(entity.get("name") or entity.get("title")) or "Spotify", songs


def _clean(text: str | None) -> str:
    return " ".join((text or "").split())  # also turns non-breaking spaces into normal ones


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", sort_text(text).replace("'", "").replace("’", "")))


def _share(wanted: set[str], there: set[str]) -> float:
    return len(wanted & there) / len(wanted) if wanted else 1.0


def score(song: Song, video: Video) -> float:
    """How well the video fits the song; 0 or less: it is something else."""
    if video.live:
        return 0.0
    title = _GUEST.sub("", _VERSION.sub("", song.title)) or song.title
    there = _words(f"{video.title} {video.channel}")
    title_share = _share(_words(title), there)
    channel = sort_text(video.channel).replace(" ", "")
    artist_share = max(
        (
            # "TaylorSwiftVEVO" contains the name, but not as words
            1.0 if sort_text(artist).replace(" ", "") in channel else _share(_words(artist), there)
            for artist in song.artist.split(", ")
        ),
        default=1.0,
    )
    if title_share < 0.6 or artist_share < 0.5:
        return 0.0
    result = 2 * title_share + artist_share
    if song.duration and video.duration:
        difference = abs(song.duration - video.duration)
        if difference > max(45, song.duration * 0.3):
            return 0.0
        result += 1.5 - difference / 15
    if channel.endswith(("-topic", "vevo")):
        result += 0.5
    own = _words(f"{song.title} {song.artist}")
    result -= 1.5 * len((_words(video.title) & _OTHER) - own)
    return result


def match(song: Song, videos: list[Video]) -> Video | None:
    """The video that fits best, named like the song on Spotify."""
    best = max(videos, key=lambda video: score(song, video), default=None)
    if best is None or score(song, best) <= 0:
        return None
    return replace(best, title=song.title, artist=song.artist)


def find(
    songs: list[Song], on_progress: Callable[[int], None], cancelled: Callable[[], bool]
) -> tuple[list[Video], list[Song]]:
    """Look for the songs on YouTube. Returns (videos in the same order, songs that were not found)."""
    waiting: queue.SimpleQueue[int] = queue.SimpleQueue()
    for index in range(len(songs)):
        waiting.put(index)
    results: dict[int, Video | None] = {}
    errors: list[Exception] = []

    def work() -> None:
        while not cancelled() and len(errors) < WORKERS:
            try:
                index = waiting.get_nowait()
            except queue.Empty:
                return
            song = songs[index]
            try:
                videos = list(islice(youtube.search(f"{song.artist} {song.title}".strip()), CANDIDATES))
            except Exception as error:
                errors.append(error)
                continue
            results[index] = match(song, videos)
            on_progress(len(results))

    # daemon threads, so quitting does not wait for them
    threads = [threading.Thread(target=work, daemon=True) for _ in range(WORKERS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if errors and (len(errors) >= WORKERS or not results):
        raise errors[0]  # no connection, or YouTube has had enough
    videos = {video.id: video for index in range(len(songs)) if (video := results.get(index))}
    return list(videos.values()), [song for index, song in enumerate(songs) if results.get(index) is None]
