"""Works out what was typed into the add box: a link, a file path or a search."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from urllib.parse import parse_qs, unquote, urlsplit
from urllib.request import url2pathname


class Kind(Enum):
    EMPTY = "empty"
    VIDEO = "video"  # value: video id
    PLAYLIST = "playlist"  # value: playlist id
    SPOTIFY = "spotify"  # value: "playlist/<id>" or "album/<id>"
    PATH = "path"  # value: path of a file or folder
    SEARCH = "search"  # value: text to search for
    UNSUPPORTED = "unsupported"  # value: explanation to show to the user


@dataclass(frozen=True, slots=True)
class Query:
    kind: Kind
    value: str = ""


_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}
_SHORT_HOSTS = {"youtu.be", "www.youtu.be"}
_SPOTIFY = re.compile(
    r"(?:https?://)?open\.spotify\.com/(?:intl-[\w-]+/)?(?:embed/)?(?:user/[^/\s]+/)?(\w+)/([A-Za-z0-9]+)(?:[/?#]\S*)?"
    r"|spotify:(?:user:[^:\s]+:)?(\w+):([A-Za-z0-9]+)",
    re.IGNORECASE,
)
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_LIST_ID = re.compile(r"[A-Za-z0-9_-]{2,}")
_URL = re.compile(r"^(?:https?://)?(?=[^\s/]+\.[a-z]{2,}(?:[/?#]|$))", re.IGNORECASE)
_PATH = re.compile(r"^(?:/|~[/\\]|~$|\.{1,2}[/\\]|[A-Za-z]:[/\\]|\\\\)")


def parse(text: str) -> Query:
    text = text.strip()
    if not text:
        return Query(Kind.EMPTY)
    if path := _as_path(text):
        return Query(Kind.PATH, path)
    if found := _SPOTIFY.fullmatch(text):
        kind, spotify_id = (found[1] or found[3]).lower(), found[2] or found[4]
        if kind in ("playlist", "album"):
            return Query(Kind.SPOTIFY, f"{kind}/{spotify_id}")
        return Query(Kind.UNSUPPORTED, "From Spotify, only links to playlists and albums are supported.")
    if " " not in text and (re.match(r"https?://", text, re.IGNORECASE) or _is_youtube(text)):
        return _parse_url(text)
    return Query(Kind.SEARCH, text)


def playlist_id(url: str) -> str | None:
    """The playlist a YouTube link belongs to, even if the link is for a video inside it."""
    url = url.strip()
    if not _is_youtube(url):
        return None
    found = parse_qs(_split(url).query).get("list", [""])[0]
    return found if _LIST_ID.fullmatch(found) else None


def _as_path(text: str) -> str | None:
    """Files dragged onto the terminal may arrive quoted, backslash-escaped or as file://."""
    if len(text) > 2 and text[0] == text[-1] and text[0] in "'\"":
        inner = text[1:-1]
        return inner if _PATH.match(inner) else None
    if text.lower().startswith("file://"):
        parts = urlsplit(text)
        return url2pathname(parts.path) if "%" in parts.path else unquote(parts.path)
    if not _PATH.match(text):
        return None
    if text[0] in "/~.":  # shell escapes such as "\ "; backslashes in Windows paths are kept
        text = re.sub(r"\\([\s'\"()\[\]&;!$`\\])", r"\1", text)
    return text


def _split(url: str):
    return urlsplit(url if "://" in url else f"https://{url}")


def _is_youtube(text: str) -> bool:
    if not _URL.match(text):
        return False
    try:
        host = (_split(text).hostname or "").lower()
    except ValueError:
        return False
    return host in _HOSTS or host in _SHORT_HOSTS


def _parse_url(url: str) -> Query:
    if not _is_youtube(url):
        return Query(Kind.UNSUPPORTED, "Only links to YouTube and to Spotify playlists are supported.")
    parts = _split(url)
    query = parse_qs(parts.query)
    segments = [segment for segment in parts.path.split("/") if segment]

    video = None
    if parts.hostname.lower() in _SHORT_HOSTS:
        video = segments[0] if segments else None
    elif segments[:1] == ["watch"]:
        # a single video even with "list": the link was copied while playing from a playlist
        video = query.get("v", [None])[0]
    elif len(segments) >= 2 and segments[0] in ("shorts", "live", "embed", "v"):
        video = segments[1]
    if video and _VIDEO_ID.fullmatch(video):
        return Query(Kind.VIDEO, video)

    playlist = query.get("list", [None])[0]
    if playlist and _LIST_ID.fullmatch(playlist) and segments[:1] in (["playlist"], ["watch"]):
        return Query(Kind.PLAYLIST, playlist)
    return Query(Kind.UNSUPPORTED, "This link does not point to a song or a playlist.")
