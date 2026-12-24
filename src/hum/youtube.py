"""yt-dlp sarmalayıcısı: arama, oynatma listesi okuma ve tek video indirme.

yt-dlp yavaş yüklendiği için ilk kullanımda, yani arka plan iş parçacığında
içe aktarılır. Buradaki işlevler ağ beklediğinden arayüz iş parçacığında çağrılmaz.
"""

from __future__ import annotations

import errno
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .paths import CACHE_DIR

ORIGINAL = "original"
MP3 = "mp3"

_UNAVAILABLE = {"[Private video]", "[Deleted video]"}


@dataclass(frozen=True, slots=True)
class Video:
    id: str
    title: str = ""  # boşsa henüz bilinmiyor (link yapıştırıldı)
    channel: str = ""
    duration: float | None = None
    live: bool = False


class Cancelled(Exception):
    """İndirme kullanıcı tarafından ya da çıkışta durduruldu."""


class DownloadFailed(Exception):
    """Mesajı doğrudan kullanıcıya gösterilir."""


class _Quiet:
    """yt-dlp'nin ekrana yazıp arayüzü bozmasını önler."""

    def debug(self, message: str) -> None: ...
    def info(self, message: str) -> None: ...
    def warning(self, message: str) -> None: ...
    def error(self, message: str) -> None: ...


def _client(**options):
    from yt_dlp import YoutubeDL

    return YoutubeDL(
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


def search(text: str, limit: int = 10) -> list[Video]:
    with _client(extract_flat=True) as client:
        result = client.extract_info(f"ytsearch{limit}:{text}", download=False)
    return [_video(entry) for entry in result.get("entries") or [] if entry]


def fetch_playlist(playlist_id: str) -> tuple[str, list[Video]]:
    """(liste adı, videolar). Gizli ve silinmiş videolar ile yinelenenler atlanır."""
    with _client(extract_flat=True) as client:
        result = client.extract_info(f"https://www.youtube.com/playlist?list={playlist_id}", download=False)
    videos = {
        entry["id"]: _video(entry)
        for entry in result.get("entries") or []
        if entry and entry.get("title") not in _UNAVAILABLE
    }
    return result.get("title") or "Oynatma listesi", list(videos.values())


def download(
    video_id: str,
    folder: Path,
    audio_format: str,
    on_info: Callable[[Video], None],
    on_progress: Callable[[float], None],
    cancelled: Callable[[], bool],
) -> Path:
    """Sesi folder içine indirir ve dosyanın yolunu döndürür.

    on_progress 0-1 arası değer alır; 1, indirmenin bitip dönüştürmenin başladığını gösterir.
    """

    def check(info: dict, *, incomplete: bool) -> None:
        if cancelled():
            raise Cancelled
        if incomplete:
            return
        video = _video(info)
        if video.live:
            raise DownloadFailed("Canlı yayın indirilemez.")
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
        # "best" sesi yeniden kodlamadan kendi biçiminde (opus, m4a) dosyaya alır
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


_UPDATE_HINT = "YouTube değişmiş olabilir; hum'u güncellemeyi dene (README, “Sorun giderme”)."
_MESSAGES = [
    (r"private video|video is private", "Video gizli."),
    (
        r"confirm your age|age.restricted|inappropriate for some users",
        "Video yaş sınırlı, giriş yapmadan indirilemiyor.",
    ),
    (r"not a bot", "YouTube bu ağdan gelen istekleri geçici olarak engelledi. Bir süre sonra tekrar dene."),
    (r"members.only|join this channel", "Video yalnızca kanal üyelerine açık."),
    (r"in your country|geo.?restrict", "Video bulunduğun ülkede açık değil."),
    (r"copyright", "Video telif hakkı nedeniyle kaldırılmış."),
    (r"premieres in|live event will begin", "Video henüz yayınlanmadı."),
    (r"playlist does not exist|unviewable", "Oynatma listesi bulunamadı ya da gizli."),
    (
        r"video unavailable|is unavailable|not available|has been removed|removed by|account.*terminated",
        "Video kaldırılmış ya da kullanılamıyor.",
    ),
    (r"http error 429|too many requests", "YouTube çok fazla istek aldı. Bir süre sonra tekrar dene."),
    (
        r"getaddrinfo|name resolution|name or service|nodename|network is unreachable|failed to resolve"
        r"|connection (?:refused|reset|aborted)|no route to host|unable to connect",
        "İnternet bağlantısı kurulamadı.",
    ),
    (r"timed? ?out", "Bağlantı zaman aşımına uğradı."),
    (r"no space left", "Diskte yer kalmadı."),
    (r"ffmpeg|ffprobe|postprocessing|audio conversion", "Ses dönüştürülemedi (ffmpeg hatası)."),
    (r"http error 403|forbidden", f"YouTube indirmeyi reddetti. {_UPDATE_HINT}"),
    (r"requested format|unable to extract|failed to extract|nsig|signature", f"Ses akışı bulunamadı. {_UPDATE_HINT}"),
]


def explain(error: BaseException) -> str:
    """Hatayı kullanıcının anlayacağı bir cümleye çevirir."""
    if isinstance(error, DownloadFailed):
        return str(error)
    if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EACCES, errno.EPERM, errno.EROFS):
        if error.errno == errno.ENOSPC:
            return "Diskte yer kalmadı."
        return f"Klasöre yazılamıyor: {error.filename or 'izin yok'}"
    text = str(error)
    for pattern, message in _MESSAGES:
        if re.search(pattern, text, re.IGNORECASE):
            return message
    text = re.sub(r"^ERROR:\s*|\[[\w:]+\]\s*(?:[\w-]{11}:\s*)?", "", text).split("; please report")[0]
    return f"Beklenmeyen hata: {text.strip().splitlines()[0][:200] if text.strip() else type(error).__name__}"
