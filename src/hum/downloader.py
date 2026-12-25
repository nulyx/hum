"""Download queue: at most 3 downloads at a time, in the background.

Pending jobs are stored as "queued" in the database, so if the app is closed
they continue where they left off on the next start. If hum is open twice, both
have the same jobs; the lock on a job's folder keeps them from doing one at once.
"""

from __future__ import annotations

import fcntl
import os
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
    """on_change(track_id) is called on a download thread when a track's record changes."""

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
        self._active: dict[int, float | None] = {}  # None: waiting, 0-1: downloading, 1: converting
        self._finish_lock = threading.Lock()
        self._stopping = False
        self._threads = [threading.Thread(target=self._work, daemon=True) for _ in range(WORKERS)]

    def start(self) -> None:
        for track in self._db.queued_tracks():
            self._enqueue(track.id)
        for thread in self._threads:
            thread.start()

    def stop(self) -> None:
        """Interrupt running downloads; unfinished ones continue on the next start."""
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
        """Queue the videos. Returns the counts of (to download, already in the library)."""
        to_fetch, existing = [], 0
        with self._db.transaction():
            for video in videos:
                track = self._db.track_by_youtube_id(video.id)
                if track is None:
                    if video.artist:
                        artist, title = video.artist, video.title
                    elif video.title:
                        artist, title = split_title(video.title, video.channel)
                    else:
                        artist, title = "", f"youtu.be/{video.id}"
                    track_id = self._db.add_track(
                        title, artist, video.duration, youtube_id=video.id, status=QUEUED, folder=folder
                    )
                    if video.artist:
                        self._db.edit_track(track_id, title, artist)  # the name on YouTube must not replace it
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
                continue  # cancelled while waiting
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

        def cancelled() -> bool:
            return self._stopping or track_id not in self._active

        folder = self._work_dir / track.youtube_id
        lock = _claim(folder, cancelled)
        try:
            track = self._db.track(track_id)  # it may have changed while waiting for the folder
            if track is None:
                raise Cancelled
            if track.status == QUEUED:  # otherwise another hum has done it
                self._finish(track_id, self._fetch_into(folder, track, cancelled))
        except Cancelled:
            if not self._stopping:
                shutil.rmtree(folder, ignore_errors=True)
            raise
        else:
            shutil.rmtree(folder, ignore_errors=True)
        finally:
            os.close(lock)

    def _fetch_into(self, folder: Path, track: Track, cancelled: Callable[[], bool]) -> Path:
        def on_info(video: Video) -> None:
            artist, title = split_title(video.title, video.channel)
            self._db.set_metadata(track.id, title, artist, video.duration)
            self._on_change(track.id)

        def on_progress(fraction: float) -> None:
            if track.id in self._active:
                self._active[track.id] = fraction

        on_progress(0.0)
        audio_format = self._db.get("audio_format", youtube.ORIGINAL)
        return self._fetch(track.youtube_id, folder, audio_format, on_info, on_progress, cancelled)

    def _finish(self, track_id: int, source: Path) -> None:
        """Tag the file and move it to the target folder as "Artist - Title"."""
        with self._finish_lock:  # two tracks with the same name may finish at once
            track = self._db.track(track_id)
            if track is None:
                raise Cancelled
            write_tags(source, track.title, track.artist)
            folder = Path(track.folder)
            folder.mkdir(parents=True, exist_ok=True)
            target = unique_path(folder, safe_filename(track.label), source.suffix)
            shutil.move(source, target)
            self._db.set_ready(track_id, target)
            if self._db.track(track_id) is None:  # deleted right while it was being moved
                target.unlink(missing_ok=True)


def _claim(folder: Path, cancelled: Callable[[], bool]) -> int:
    """Create and lock the folder, and return the open lock.

    Waits while a cancelled download of the same video is still ending, or while another hum downloads it.
    """
    while not cancelled():
        folder.mkdir(parents=True, exist_ok=True)
        try:
            lock = os.open(folder, os.O_RDONLY)
        except FileNotFoundError:  # its last user has just removed it
            continue
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if os.path.samestat(os.fstat(lock), os.stat(folder)):
                return lock
        except (BlockingIOError, FileNotFoundError):
            pass
        except OSError:  # a file system without locks
            return lock
        os.close(lock)
        time.sleep(0.1)
    raise Cancelled


def needs_download(track: Track) -> bool:
    """Is this a YouTube track whose file is missing and not being downloaded?"""
    if track.youtube_id is None or track.status == QUEUED:
        return False
    return track.status == ERROR or (track.status == READY and not Path(track.path).exists())
