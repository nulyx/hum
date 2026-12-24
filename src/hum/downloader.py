"""İndirme kuyruğu: arka planda en fazla 3 eşzamanlı indirme.

Sıradaki işler veritabanında "queued" olarak durur; uygulama kapanırsa bir
sonraki açılışta kaldığı yerden sürer.
"""

from __future__ import annotations

import queue
import shutil
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from . import youtube
from .db import ERROR, QUEUED, READY, Database, Track
from .library import write_tags
from .paths import safe_filename, unique_path
from .titles import split_title
from .youtube import Cancelled, Video

WORKERS = 3


class Downloader:
    """on_change(track_id), kayıt değişince indirme iş parçacığında çağrılır."""

    def __init__(
        self,
        db: Database,
        work_dir: Path,
        on_change: Callable[[int], None],
        fetch: Callable[..., Path] = youtube.download,
    ) -> None:
        self._db = db
        self._work_dir = work_dir
        self._on_change = on_change
        self._fetch = fetch
        self._queue: queue.SimpleQueue[int | None] = queue.SimpleQueue()
        self._active: dict[int, float | None] = {}  # None: sırada, 0-1: iniyor, 1: dönüştürülüyor
        self._finish_lock = threading.Lock()
        self._stopping = False
        self._threads = [threading.Thread(target=self._work, daemon=True) for _ in range(WORKERS)]

    def start(self) -> None:
        for track in self._db.queued_tracks():
            self._enqueue(track.id)
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        """Süren indirmeleri keser; yarım kalanlar sonraki açılışta sürer."""
        self._stopping = True
        for _ in self._threads:
            self._queue.put(None)
        deadline = time.monotonic() + 2
        for thread in self._threads:
            if thread.is_alive():
                thread.join(max(0, deadline - time.monotonic()))

    def progress(self) -> dict[int, float | None]:
        return self._active.copy()

    def add(self, videos: Iterable[Video], playlist_id: int | None, folder: Path) -> tuple[int, int]:
        """Videoları sıraya alır. (inecek, zaten kütüphanede olan) sayısını döndürür."""
        to_fetch, existing = [], 0
        with self._db.transaction():
            for video in videos:
                track = self._db.track_by_youtube_id(video.id)
                if track is None:
                    artist, title = (
                        split_title(video.title, video.channel) if video.title else ("", f"youtu.be/{video.id}")
                    )
                    track_id = self._db.add_track(
                        title, artist, video.duration, youtube_id=video.id, status=QUEUED, folder=folder
                    )
                    to_fetch.append(track_id)
                else:
                    track_id = track.id
                    if needs_download(track):
                        self._db.set_queued(track_id)
                        to_fetch.append(track_id)
                    else:
                        existing += 1
                if playlist_id is not None:
                    self._db.add_to_playlist(playlist_id, track_id)
        for track_id in to_fetch:
            self._enqueue(track_id)
        return len(to_fetch), existing

    def retry(self, track_id: int) -> None:
        self._db.set_queued(track_id)
        self._enqueue(track_id)

    def cancel(self, track_id: int) -> None:
        self._active.pop(track_id, None)

    def _enqueue(self, track_id: int) -> None:
        if track_id not in self._active:
            self._active[track_id] = None
            self._queue.put(track_id)

    def _work(self) -> None:
        while (track_id := self._queue.get()) is not None and not self._stopping:
            if track_id not in self._active:
                continue  # sıradayken iptal edildi
            try:
                self._download(track_id)
            except Cancelled:
                pass
            except Exception as error:
                if self._stopping:
                    return
                self._db.set_error(track_id, youtube.explain(error))
            self._active.pop(track_id, None)
            if not self._stopping:
                self._on_change(track_id)

    def _download(self, track_id: int) -> None:
        track = self._db.track(track_id)
        if track is None:
            raise Cancelled
        folder = self._work_dir / track.youtube_id
        folder.mkdir(parents=True, exist_ok=True)

        def cancelled() -> bool:
            return self._stopping or track_id not in self._active

        def on_info(video: Video) -> None:
            artist, title = split_title(video.title, video.channel)
            self._db.set_metadata(track_id, title, artist, video.duration)
            self._on_change(track_id)

        def on_progress(fraction: float) -> None:
            if track_id in self._active:
                self._active[track_id] = fraction

        on_progress(0.0)
        try:
            source = self._fetch(
                track.youtube_id,
                folder,
                self._db.get("audio_format", youtube.ORIGINAL),
                on_info,
                on_progress,
                cancelled,
            )
            self._finish(track_id, source)
        except Cancelled:
            if not self._stopping:
                shutil.rmtree(folder, ignore_errors=True)
            raise
        shutil.rmtree(folder, ignore_errors=True)

    def _finish(self, track_id: int, source: Path) -> None:
        """Dosyayı etiketleyip "Sanatçı - Şarkı" adıyla hedef klasöre taşır."""
        with self._finish_lock:  # aynı adlı iki şarkı aynı anda bitebilir
            track = self._db.track(track_id)
            if track is None:
                raise Cancelled
            write_tags(source, track.title, track.artist)
            folder = Path(track.folder)
            folder.mkdir(parents=True, exist_ok=True)
            target = unique_path(folder, safe_filename(track.label), source.suffix)
            shutil.move(source, target)
            self._db.set_ready(track_id, target)
            if self._db.track(track_id) is None:  # tam taşınırken silindi
                target.unlink(missing_ok=True)


def needs_download(track: Track) -> bool:
    """YouTube şarkısının dosyası yok ve inmiyor mu?"""
    if track.youtube_id is None or track.status == QUEUED:
        return False
    return track.status == ERROR or (track.status == READY and not Path(track.path).exists())
