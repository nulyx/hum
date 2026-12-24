"""Ekleme kutusuna yazılanın ne olduğunu anlar: link, dosya yolu ya da arama."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from urllib.parse import parse_qs, unquote, urlsplit
from urllib.request import url2pathname


class Kind(Enum):
    EMPTY = "empty"
    VIDEO = "video"  # value: video kimliği
    PLAYLIST = "playlist"  # value: oynatma listesi kimliği
    PATH = "path"  # value: dosya ya da klasör yolu
    SEARCH = "search"  # value: aranacak metin
    UNSUPPORTED = "unsupported"  # value: kullanıcıya gösterilecek açıklama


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
    if " " not in text and (re.match(r"https?://", text, re.IGNORECASE) or _is_youtube(text)):
        return _parse_url(text)
    return Query(Kind.SEARCH, text)


def _as_path(text: str) -> str | None:
    """Terminale sürüklenen dosyalar tırnaklı, ters bölülü ya da file:// olarak gelebilir."""
    if len(text) > 2 and text[0] == text[-1] and text[0] in "'\"":
        inner = text[1:-1]
        return inner if _PATH.match(inner) else None
    if text.lower().startswith("file://"):
        parts = urlsplit(text)
        return url2pathname(parts.path) if "%" in parts.path else unquote(parts.path)
    if not _PATH.match(text):
        return None
    if text[0] in "/~.":  # "\ " gibi kabuk kaçışları; Windows yollarında ters bölüye dokunulmaz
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
        return Query(Kind.UNSUPPORTED, "Yalnızca YouTube linkleri destekleniyor.")
    parts = _split(url)
    query = parse_qs(parts.query)
    segments = [segment for segment in parts.path.split("/") if segment]

    video = None
    if parts.hostname.lower() in _SHORT_HOSTS:
        video = segments[0] if segments else None
    elif segments[:1] == ["watch"]:
        # "list" de olsa tek video sayılır: link, listenin içinden çalarken kopyalanmıştır
        video = query.get("v", [None])[0]
    elif len(segments) >= 2 and segments[0] in ("shorts", "live", "embed", "v"):
        video = segments[1]
    if video and _VIDEO_ID.fullmatch(video):
        return Query(Kind.VIDEO, video)

    playlist = query.get("list", [None])[0]
    if playlist and _LIST_ID.fullmatch(playlist) and segments[:1] in (["playlist"], ["watch"]):
        return Query(Kind.PLAYLIST, playlist)
    return Query(Kind.UNSUPPORTED, "Bu link bir şarkıya ya da oynatma listesine ait değil.")
