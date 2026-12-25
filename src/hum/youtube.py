"""yt-dlp wrapper: searching, reading playlists and downloading a single video.

yt-dlp is slow to load, so it is imported on first use, on a background thread.
These functions wait for the network and must not be called on the UI thread.
"""

from __future__ import annotations

import errno
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode

from .paths import CACHE_DIR

ORIGINAL = "original"
MP3 = "mp3"
OPEN_SECONDS = 12  # how long to wait for YouTube to open a stream address

_ONLY_PLAYLISTS = "EgIQAw=="  # the filter in the address of YouTube's result page
_UNAVAILABLE = {"[Private video]", "[Deleted video]"}


@dataclass(frozen=True, slots=True)
class Video:
    id: str
    title: str = ""  # empty if not known yet (a link was pasted)
    channel: str = ""
    duration: float | None = None
    live: bool = False
    artist: str = ""  # known for certain, for example from Spotify; title is then just the name of the song


@dataclass(frozen=True, slots=True)
class PlaylistInfo:
    """A playlist found by searching."""

    id: str
    title: str
    channel: str = ""
    count: int | None = None  # YouTube does not always tell


class Cancelled(Exception):
    """The download was stopped by the user or because the app is closing."""


class DownloadFailed(Exception):
    """Its message is shown to the user as is."""


class _Quiet:
    """Keeps yt-dlp from printing over the UI."""

    def debug(self, message: str) -> None: ...
    def info(self, message: str) -> None: ...
    def warning(self, message: str) -> None: ...
    def error(self, message: str) -> None: ...


_loading = threading.Lock()


def _load():
    """Import yt-dlp. Its modules import each other, so two threads must not start with that at once."""
    with _loading:
        import yt_dlp
        import yt_dlp.networking.exceptions

    return yt_dlp


def _client(**options):
    return _load().YoutubeDL(
        {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "logger": _Quiet(),
            "color": "never",
            "socket_timeout": 20,
            "cachedir": str(CACHE_DIR / "yt-dlp"),
            **options,
        }
    )


def _video(entry: dict) -> Video:
    return Video(
        id=entry["id"],
        title=entry.get("title") or "",
        channel=entry.get("channel") or entry.get("uploader") or "",
        duration=entry.get("duration"),
        live=entry.get("live_status") in ("is_live", "is_upcoming"),
    )


def search(text: str) -> Iterator[Video]:
    """All results of a search; YouTube is asked for the next page only when they are needed."""
    seen = set()
    with _client(extract_flat=True) as client:
        result = client.extract_info(f"ytsearchall:{text}", download=False, process=False)
        for entry in result.get("entries") or []:
            if entry and entry["id"] not in seen:
                seen.add(entry["id"])
                yield _video(entry)


def search_playlists(text: str) -> Iterator[PlaylistInfo]:
    """Playlists instead of videos; loads further pages like search()."""
    seen = set()
    address = "https://www.youtube.com/results?" + urlencode({"search_query": text, "sp": _ONLY_PLAYLISTS})
    with _client(extract_flat=True) as client:
        result = client.extract_info(address, download=False, process=False)
        for entry in result.get("entries") or []:
            if not entry or not entry.get("title") or entry["id"] in seen:
                continue
            seen.add(entry["id"])
            # radio mixes (RD…) are endless and different for everyone; RDCLAK… are YouTube Music's own lists
            if not entry["id"].startswith("RD") or entry["id"].startswith("RDCLAK"):
                yield PlaylistInfo(
                    entry["id"],
                    entry["title"],
                    entry.get("channel") or entry.get("uploader") or "",
                    entry.get("playlist_count"),
                )


def read_page(address: str) -> bytes:
    """Download something small that is not a video."""
    with _client() as client, client.urlopen(_load().networking.Request(address)) as response:
        return response.read()


def thumbnail(video_id: str) -> bytes:
    """The picture of a video, as JPEG."""
    try:
        return read_page(f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg")
    except _load().networking.exceptions.HTTPError:  # only newer videos have the large one
        return read_page(f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg")


def fetch_playlist(playlist_id: str) -> tuple[str, list[Video]]:
    """(playlist title, videos). Private, deleted and repeated videos are skipped."""
    with _client(extract_flat=True) as client:
        result = client.extract_info(f"https://www.youtube.com/playlist?list={playlist_id}", download=False)
    videos = {
        entry["id"]: _video(entry)
        for entry in result.get("entries") or []
        if entry and entry.get("title") not in _UNAVAILABLE
    }
    return result.get("title") or "Playlist", list(videos.values())


def stream(video_id: str) -> tuple[str, dict[str, str]]:
    """(address, HTTP headers) to listen to a video without downloading it."""
    with _client(format="bestaudio/best", noplaylist=True) as client:
        info = client.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
        address, headers = info["url"], info.get("http_headers") or {}
        _wait_until_open(client, address, headers)
    return address, headers


def _wait_until_open(client, address: str, headers: dict[str, str]) -> None:
    """YouTube often refuses a new address for the first seconds, which a player takes for a broken file."""
    networking = _load().networking
    Request, HTTPError = networking.Request, networking.exceptions.HTTPError

    deadline = time.monotonic() + OPEN_SECONDS
    while True:
        try:
            client.urlopen(Request(address, headers={**headers, "Range": "bytes=0-"})).close()
            return
        except HTTPError as error:
            if error.status != 403 or time.monotonic() > deadline:
                raise DownloadFailed("YouTube did not let this video be played. Try again in a moment.") from error
        time.sleep(0.3)


def download(
    video_id: str,
    folder: Path,
    audio_format: str,
    on_info: Callable[[Video], None],
    on_progress: Callable[[float], None],
    cancelled: Callable[[], bool],
) -> Path:
    """Download the audio into folder and return the path of the file.

    on_progress receives values from 0 to 1; 1 means the download is done and conversion has started.
    """

    def check(info: dict, *, incomplete: bool) -> None:
        if cancelled():
            raise Cancelled
        if incomplete:
            return
        video = _video(info)
        if video.live:
            raise DownloadFailed("Live streams cannot be downloaded.")
        on_info(video)

    def progress(status: dict) -> None:
        if cancelled():
            raise Cancelled
        if status["status"] == "finished":
            on_progress(1.0)
        elif status["status"] == "downloading":
            total = status.get("total_bytes") or status.get("total_bytes_estimate")
            if total:
                on_progress(min(0.99, status.get("downloaded_bytes", 0) / total))

    options = {
        "format": "bestaudio/best",
        "outtmpl": str(folder / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "match_filter": check,
        "progress_hooks": [progress],
        # "best" extracts the audio in its own format (opus, m4a) without re-encoding
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3" if audio_format == MP3 else "best",
                "preferredquality": "0",
            }
        ],
    }
    with _client(**options) as client:
        info = client.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=True)
    if cancelled():
        raise Cancelled
    return Path(info["requested_downloads"][0]["filepath"])


_UPDATE_HINT = "YouTube may have changed; try updating (see “Troubleshooting” in the README)."
_MESSAGES = [
    (r"private video|video is private", "The video is private."),
    (
        r"confirm your age|age.restricted|inappropriate for some users",
        "The video is age-restricted and cannot be downloaded without signing in.",
    ),
    (r"not a bot", "YouTube is temporarily blocking requests from this network. Try again later."),
    (r"members.only|join this channel", "The video is for channel members only."),
    (r"in your country|geo.?restrict", "The video is not available in your country."),
    (r"copyright", "The video was removed for copyright reasons."),
    (r"premieres in|live event will begin", "The video has not been released yet."),
    (r"playlist does not exist|unviewable", "The playlist does not exist or is private."),
    (
        r"video unavailable|is unavailable|not available|has been removed|removed by|account.*terminated",
        "The video was removed or is unavailable.",
    ),
    (r"http error 429|too many requests", "Too many requests to YouTube. Try again later."),
    (
        r"getaddrinfo|name resolution|name or service|nodename|network is unreachable|failed to resolve"
        r"|connection (?:refused|reset|aborted)|no route to host|unable to connect",
        "No internet connection.",
    ),
    (r"timed? ?out", "The connection timed out."),
    (r"no space left", "The disk is full."),
    (r"ffmpeg|ffprobe|postprocessing|audio conversion", "The audio could not be converted (ffmpeg error)."),
    (r"http error 403|forbidden", f"YouTube refused the download. {_UPDATE_HINT}"),
    (
        r"requested format|unable to extract|failed to extract|nsig|signature",
        f"No audio stream was found. {_UPDATE_HINT}",
    ),
]


def explain(error: BaseException) -> str:
    """Turn an error into a sentence the user can understand."""
    if isinstance(error, DownloadFailed):
        return str(error)
    if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EACCES, errno.EPERM, errno.EROFS):
        if error.errno == errno.ENOSPC:
            return "The disk is full."
        return f"Cannot write to the folder: {error.filename or 'no permission'}"
    text = str(error)
    for pattern, message in _MESSAGES:
        if re.search(pattern, text, re.IGNORECASE):
            return message
    text = re.sub(r"^ERROR:\s*|\[[\w:]+\]\s*(?:[\w-]{11}:\s*)?", "", text).split("; please report")[0]
    return f"Unexpected error: {text.strip().splitlines()[0][:200] if text.strip() else type(error).__name__}"
