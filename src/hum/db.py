"""SQLite database: tracks, playlists and settings.

A single connection is guarded by a lock, so the UI and the download threads
can safely share the same Database object.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import unicodedata
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

READY = "ready"
QUEUED = "queued"  # waiting or downloading
ERROR = "error"

SORT_KEYS = ("title", "artist", "duration", "added")

# AUTOINCREMENT: never reuse a deleted id, so that a running download cannot mistake
# another track for its own
_SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    artist     TEXT NOT NULL DEFAULT '',
    duration   REAL,
    path       TEXT UNIQUE,
    youtube_id TEXT UNIQUE,
    status     TEXT NOT NULL DEFAULT 'ready' CHECK (status IN ('ready', 'queued', 'error')),
    error      TEXT,
    folder     TEXT,
    edited     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS playlists (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT NOT NULL,
    position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS playlist_tracks (
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    track_id    INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    PRIMARY KEY (playlist_id, track_id)
);
CREATE INDEX IF NOT EXISTS playlist_tracks_track ON playlist_tracks(track_id);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# Changes made to the schema since the first release. PRAGMA user_version holds the number applied.
_MIGRATIONS = [
    """
    ALTER TABLE tracks ADD COLUMN gain REAL;
    ALTER TABLE playlists ADD COLUMN youtube_id TEXT;
    CREATE TABLE followed_videos (
        playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
        youtube_id  TEXT NOT NULL,
        PRIMARY KEY (playlist_id, youtube_id)
    );
    """,
]


@dataclass(frozen=True, slots=True)
class Track:
    id: int
    title: str
    artist: str
    duration: float | None
    path: str | None
    youtube_id: str | None
    status: str
    error: str | None
    folder: str | None  # where to download to
    gain: float | None  # volume change in dB that evens out loudness; None: not measured yet
    edited: bool  # title/artist edited by the user, a download must not overwrite them

    @property
    def label(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title


@dataclass(frozen=True, slots=True)
class Playlist:
    id: int
    name: str
    count: int
    youtube_id: str | None  # the YouTube playlist it follows


class InvalidName(ValueError):
    """The playlist name is empty or already taken."""


@lru_cache(maxsize=50_000)
def sort_text(text: str) -> str:
    """For sorting and finding: ignores case and accents."""
    text = unicodedata.normalize("NFKD", text.replace("ı", "i"))
    return "".join(c for c in text if not unicodedata.combining(c)).casefold()


def _sort_value(track: Track, key: str) -> tuple:
    title, artist = sort_text(track.title), sort_text(track.artist)
    if key == "title":
        return (title, artist)
    if key == "artist":
        return (artist, title)
    if key == "duration":
        return (track.duration or 0, title)
    if key == "added":
        return (track.id,)
    raise ValueError(f"unknown sort key: {key}")


_TRACK_COLUMNS = (
    "t.id, t.title, t.artist, t.duration, t.path, t.youtube_id, t.status, t.error, t.folder, t.gain, t.edited"
)


def _track(row: tuple) -> Track:
    return Track(*row[:-1], edited=bool(row[-1]))


class Database:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._in_transaction = False
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(_SCHEMA)
        (applied,) = self._conn.execute("PRAGMA user_version").fetchone()
        for version, script in enumerate(_MIGRATIONS[applied:], applied + 1):
            self._conn.executescript(f"BEGIN IMMEDIATE; {script} PRAGMA user_version = {version}; COMMIT;")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """All writes in the block happen, or none do. Can be nested."""
        with self._lock:
            if self._in_transaction:
                yield
                return
            self._conn.execute("BEGIN IMMEDIATE")
            self._in_transaction = True
            try:
                yield
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            finally:
                self._in_transaction = False

    def _all(self, sql: str, *args: Any) -> list[tuple]:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    def _one(self, sql: str, *args: Any) -> tuple | None:
        with self._lock:
            return self._conn.execute(sql, args).fetchone()

    def _run(self, sql: str, *args: Any) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, args)

    # --- tracks ---

    def add_track(
        self,
        title: str,
        artist: str = "",
        duration: float | None = None,
        path: Path | str | None = None,
        youtube_id: str | None = None,
        status: str = READY,
        folder: Path | str | None = None,
    ) -> int:
        cursor = self._run(
            "INSERT INTO tracks (title, artist, duration, path, youtube_id, status, folder)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            title,
            artist,
            duration,
            None if path is None else str(path),
            youtube_id,
            status,
            None if folder is None else str(folder),
        )
        return cursor.lastrowid

    def track(self, track_id: int) -> Track | None:
        row = self._one(f"SELECT {_TRACK_COLUMNS} FROM tracks t WHERE t.id = ?", track_id)
        return _track(row) if row else None

    def track_by_path(self, path: Path | str) -> Track | None:
        row = self._one(f"SELECT {_TRACK_COLUMNS} FROM tracks t WHERE t.path = ?", str(path))
        return _track(row) if row else None

    def track_by_youtube_id(self, youtube_id: str) -> Track | None:
        row = self._one(f"SELECT {_TRACK_COLUMNS} FROM tracks t WHERE t.youtube_id = ?", youtube_id)
        return _track(row) if row else None

    def known_youtube_ids(self, ids: Iterable[str]) -> set[str]:
        """The given ids that are already in the library."""
        known = {row[0] for row in self._all("SELECT youtube_id FROM tracks WHERE youtube_id IS NOT NULL")}
        return known.intersection(ids)

    def tracks(self, playlist_id: int | None = None) -> list[Track]:
        """Tracks of a playlist, or the whole library if playlist_id is None."""
        if playlist_id is not None:
            rows = self._all(
                f"SELECT {_TRACK_COLUMNS} FROM tracks t JOIN playlist_tracks pt ON pt.track_id = t.id"
                " WHERE pt.playlist_id = ? ORDER BY pt.position",
                playlist_id,
            )
            return [_track(row) for row in rows]
        tracks = [_track(row) for row in self._all(f"SELECT {_TRACK_COLUMNS} FROM tracks t")]
        key, reverse = self.library_sort
        return sorted(tracks, key=lambda t: _sort_value(t, key), reverse=reverse)

    def queued_tracks(self) -> list[Track]:
        rows = self._all(f"SELECT {_TRACK_COLUMNS} FROM tracks t WHERE t.status = ? ORDER BY t.id", QUEUED)
        return [_track(row) for row in rows]

    def edit_track(self, track_id: int, title: str, artist: str) -> None:
        """An edit by the user; a download that finishes later does not change it."""
        self._run("UPDATE tracks SET title = ?, artist = ?, edited = 1 WHERE id = ?", title, artist, track_id)

    def set_metadata(self, track_id: int, title: str, artist: str, duration: float | None) -> None:
        """Details from a download; names edited by the user are left alone."""
        self._run(
            "UPDATE tracks SET title = CASE WHEN edited THEN title ELSE ? END,"
            " artist = CASE WHEN edited THEN artist ELSE ? END,"
            " duration = COALESCE(?, duration) WHERE id = ?",
            title,
            artist,
            duration,
            track_id,
        )

    def set_duration(self, track_id: int, duration: float) -> None:
        self._run("UPDATE tracks SET duration = ? WHERE id = ?", duration, track_id)

    def set_ready(self, track_id: int, path: Path | str) -> None:
        self._run(
            "UPDATE tracks SET status = ?, error = NULL, path = ?, gain = NULL WHERE id = ?", READY, str(path), track_id
        )

    def set_gain(self, track_id: int, gain: float) -> None:
        self._run("UPDATE tracks SET gain = ? WHERE id = ?", gain, track_id)

    def tracks_without_gain(self) -> list[Track]:
        """Tracks whose loudness has not been measured yet, newest first."""
        rows = self._all(
            f"SELECT {_TRACK_COLUMNS} FROM tracks t"
            " WHERE t.status = ? AND t.path IS NOT NULL AND t.gain IS NULL ORDER BY t.id DESC",
            READY,
        )
        return [_track(row) for row in rows]

    def set_error(self, track_id: int, message: str) -> None:
        self._run("UPDATE tracks SET status = ?, error = ? WHERE id = ?", ERROR, message, track_id)

    def missing_tracks(self) -> list[Track]:
        """Tracks that failed because their file was gone; a failed download has no path."""
        rows = self._all(
            f"SELECT {_TRACK_COLUMNS} FROM tracks t WHERE t.status = ? AND t.path IS NOT NULL ORDER BY t.id", ERROR
        )
        return [_track(row) for row in rows]

    def set_found(self, track_id: int) -> None:
        """The file of a missing track is back."""
        self._run(
            "UPDATE tracks SET status = ?, error = NULL WHERE id = ? AND status = ? AND path IS NOT NULL",
            READY,
            track_id,
            ERROR,
        )

    def set_queued(self, track_id: int) -> None:
        self._run("UPDATE tracks SET status = ?, error = NULL, path = NULL WHERE id = ?", QUEUED, track_id)

    def delete_track(self, track_id: int) -> None:
        """Remove the track from the library and every playlist. The file is not touched."""
        self._run("DELETE FROM tracks WHERE id = ?", track_id)

    # --- playlists ---

    def playlists(self) -> list[Playlist]:
        rows = self._all(
            "SELECT p.id, p.name, COUNT(pt.track_id), p.youtube_id FROM playlists p"
            " LEFT JOIN playlist_tracks pt ON pt.playlist_id = p.id"
            " GROUP BY p.id ORDER BY p.position"
        )
        return [Playlist(*row) for row in rows]

    def playlist(self, playlist_id: int) -> Playlist | None:
        return next((p for p in self.playlists() if p.id == playlist_id), None)

    def _valid_name(self, name: str, ignore_id: int | None = None) -> str:
        name = " ".join(name.split())
        if not name:
            raise InvalidName("The playlist name cannot be empty.")
        for playlist_id, existing in self._all("SELECT id, name FROM playlists"):
            if playlist_id != ignore_id and existing.casefold() == name.casefold():
                raise InvalidName(f"There is already a playlist named “{existing}”.")
        return name

    def create_playlist(self, name: str) -> int:
        with self.transaction():
            name = self._valid_name(name)
            cursor = self._run(
                "INSERT INTO playlists (name, position) SELECT ?, COALESCE(MAX(position) + 1, 0) FROM playlists",
                name,
            )
            return cursor.lastrowid

    def rename_playlist(self, playlist_id: int, name: str) -> None:
        with self.transaction():
            name = self._valid_name(name, ignore_id=playlist_id)
            self._run("UPDATE playlists SET name = ? WHERE id = ?", name, playlist_id)

    def delete_playlist(self, playlist_id: int) -> None:
        """Delete the playlist; its tracks stay in the library."""
        self._run("DELETE FROM playlists WHERE id = ?", playlist_id)

    def follow(self, playlist_id: int, youtube_id: str | None) -> None:
        """Link the playlist to a YouTube playlist; None ends it."""
        with self.transaction():
            playlist = self.playlist(playlist_id)
            if playlist is None or playlist.youtube_id == youtube_id:
                return
            self._run("UPDATE playlists SET youtube_id = ? WHERE id = ?", youtube_id, playlist_id)
            self._run("DELETE FROM followed_videos WHERE playlist_id = ?", playlist_id)

    def followed_videos(self, playlist_id: int) -> set[str]:
        """Videos of the followed playlist that were handled before.

        A song the user removed from the playlist is in here too, so it does not come back.
        """
        return {
            row[0] for row in self._all("SELECT youtube_id FROM followed_videos WHERE playlist_id = ?", playlist_id)
        }

    def add_followed_videos(self, playlist_id: int, youtube_ids: Iterable[str]) -> None:
        with self.transaction():
            for youtube_id in youtube_ids:
                self._run("INSERT OR IGNORE INTO followed_videos VALUES (?, ?)", playlist_id, youtube_id)

    def move_playlist(self, playlist_id: int, delta: int) -> bool:
        with self.transaction():
            ids = [p.id for p in self.playlists()]
            if not _shift(ids, playlist_id, delta):
                return False
            for position, item in enumerate(ids):
                self._run("UPDATE playlists SET position = ? WHERE id = ?", position, item)
            return True

    def add_to_playlist(self, playlist_id: int, track_id: int) -> bool:
        """Append the track to the playlist. Returns False if it is already there."""
        with self.transaction():
            if playlist_id in self.playlists_with(track_id):
                return False
            self._run(
                "INSERT INTO playlist_tracks (playlist_id, track_id, position)"
                " SELECT ?, ?, COALESCE(MAX(position) + 1, 0) FROM playlist_tracks WHERE playlist_id = ?",
                playlist_id,
                track_id,
                playlist_id,
            )
            return True

    def remove_from_playlist(self, playlist_id: int, track_id: int) -> None:
        self._run("DELETE FROM playlist_tracks WHERE playlist_id = ? AND track_id = ?", playlist_id, track_id)

    def playlists_with(self, track_id: int) -> set[int]:
        return {row[0] for row in self._all("SELECT playlist_id FROM playlist_tracks WHERE track_id = ?", track_id)}

    def move_track(self, playlist_id: int, track_id: int, delta: int) -> bool:
        with self.transaction():
            ids = [t.id for t in self.tracks(playlist_id)]
            if not _shift(ids, track_id, delta):
                return False
            self._write_order(playlist_id, ids)
            return True

    def sort_playlist(self, playlist_id: int, key: str, reverse: bool = False) -> None:
        with self.transaction():
            tracks = sorted(self.tracks(playlist_id), key=lambda t: _sort_value(t, key), reverse=reverse)
            self._write_order(playlist_id, [t.id for t in tracks])

    def _write_order(self, playlist_id: int, track_ids: list[int]) -> None:
        for position, track_id in enumerate(track_ids):
            self._run(
                "UPDATE playlist_tracks SET position = ? WHERE playlist_id = ? AND track_id = ?",
                position,
                playlist_id,
                track_id,
            )

    # --- settings ---

    def get(self, key: str, default: Any = None) -> Any:
        row = self._one("SELECT value FROM settings WHERE key = ?", key)
        return json.loads(row[0]) if row else default

    def set(self, key: str, value: Any) -> None:
        self._run("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", key, json.dumps(value))

    @property
    def library_sort(self) -> tuple[str, bool]:
        """Order of the “All songs” view: (key, reversed)."""
        key, reverse = self.get("library_sort", ["added", False])
        return key, reverse

    @library_sort.setter
    def library_sort(self, value: tuple[str, bool]) -> None:
        self.set("library_sort", list(value))


def _shift(items: list[int], item: int, delta: int) -> bool:
    """Shift the item within the list. Returns False if it did not move."""
    if item not in items:
        return False
    old = items.index(item)
    new = max(0, min(len(items) - 1, old + delta))
    items.insert(new, items.pop(old))
    return new != old
