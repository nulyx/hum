"""The app and its main screen: connects the keys to the database and the player."""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable
from math import ceil
from pathlib import Path
from time import monotonic
from typing import Any

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import Screen
from textual.widgets import Input, OptionList, Static

from .. import links, youtube
from ..db import ERROR, QUEUED, READY, Database, InvalidName, Playlist, Track, sort_text
from ..downloader import Downloader
from ..library import write_tags
from ..loudness import LoudnessScanner
from ..paths import CACHE_DIR, DEFAULT_MUSIC_DIR, display_path
from ..player import AUDIO_DEVICE_ERROR, Player
from ..playqueue import PlayQueue
from ..youtube import MP3, ORIGINAL, Video
from .dialogs import AddDialog, ChoiceDialog, FormDialog, HelpDialog, Target, valid_folder
from .jobs import JobDone, run_in_background
from .themes import DEFAULT, NAMES, OWN, label
from .widgets import FindBox, NowPlaying, Shortcuts, Sidebar, SongTable, count, format_time

SORTS = [("Title", "title"), ("Artist", "artist"), ("Length", "duration"), ("Date added", "added")]
MAX_FAILURES = 3  # stop after this many files in a row fail to play
SLEEP_MINUTES = (15, 30, 45, 60, 90)
AFTER_SONG = "after this song"
SAVE_SECONDS = 5  # how often the position is saved for the next start


class MainScreen(Screen):
    BINDINGS = [
        Binding("slash", "add"),
        Binding("f", "find"),
        Binding("escape", "clear_find"),
        Binding("space", "toggle_pause"),
        Binding("n", "next"),
        Binding("p", "previous"),
        # priority, so that the table and the lists do not take these keys
        Binding("left", "seek(-5)", priority=True),
        Binding("right", "seek(5)", priority=True),
        Binding("shift+up", "move(-1)", priority=True),
        Binding("shift+down", "move(1)", priority=True),
        Binding("plus,equals_sign", "volume(5)"),
        Binding("minus", "volume(-5)"),
        Binding("s", "shuffle"),
        Binding("r", "repeat"),
        Binding("x", "play_next"),
        Binding("z", "sleep"),
        Binding("u", "update_followed"),
        Binding("a", "add_to_playlist"),
        Binding("e", "edit"),
        Binding("d", "remove"),
        Binding("D", "delete"),
        Binding("t", "retry"),
        Binding("o", "sort"),
        Binding("comma", "settings"),
        Binding("question_mark", "help"),
        Binding("q", "app.quit"),
    ]

    app: HumApp

    def __init__(self) -> None:
        super().__init__()
        self.playlist_id: int | None = None  # the open playlist; None: All songs
        self.tracks: list[Track] = []  # its tracks, whether the find box hides them or not

    def compose(self) -> ComposeResult:
        with Horizontal(id="body"):
            yield Sidebar(id="sidebar")
            with Vertical(id="main"):
                yield FindBox(placeholder="find by title or artist", id="find")
                yield SongTable(id="songs")
                yield Static(id="empty")
        yield NowPlaying()
        yield Shortcuts()

    def on_mount(self) -> None:
        self.sidebar = self.query_one(Sidebar)
        self.songs = self.query_one(SongTable)
        self.find = self.query_one(FindBox)
        self.sidebar.border_title = "Playlists"
        last = self.app.db.get("last_playlist")
        if last is not None and self.app.db.playlist(last):
            self.playlist_id = last
        self.songs.focus()
        self.call_after_refresh(self.app.restore)
        self.set_interval(0.25, self.tick)
        self.app.theme_changed_signal.subscribe(self, self.recolor)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # these keys have priority, but in the find box they belong to the text
        return not (action in ("seek", "move") and self.focused is self.find)

    # --- view ---

    def recolor(self, _theme: object) -> None:
        self.reload()
        self.query_one(NowPlaying).refresh()
        self.query_one(Shortcuts).refresh()

    def reload(self) -> None:
        """Redraw the playlists and tracks from the database."""
        db = self.app.db
        playlist = None if self.playlist_id is None else db.playlist(self.playlist_id)
        if playlist is None:
            self.playlist_id = None
        self.tracks = db.tracks(self.playlist_id)
        self.sidebar.show(len(self.tracks) if playlist is None else len(db.tracks()), db.playlists(), self.playlist_id)
        if self.tracks:
            empty = "Nothing matches.\n\nPress Esc to see all songs."
        elif playlist and playlist.youtube_id:
            empty = "This playlist is empty.\n\nPress u to get the songs of the YouTube playlist it follows."
        elif playlist:
            empty = "This playlist is empty.\n\nPress / to add songs,\nor press a on a song in another list."
        else:
            empty = "No songs yet.\n\nPress / to add some."
        self.query_one("#empty", Static).update(empty)
        self.query_one("#main").border_title = (playlist.name if playlist else "All songs").replace("[", r"\[")
        self.show_tracks()

    def show_tracks(self) -> None:
        """Show the tracks of the open playlist that match the find box."""
        tracks = everything = self.tracks
        words = sort_text(self.find.value).split()
        if words:
            tracks = [t for t in tracks if all(word in sort_text(f"{t.title} {t.artist}") for word in words)]
        self.songs.show(tracks, self.app.playing_id, self.app.progress(), self.app.queue.upcoming)

        main = self.query_one("#main")
        length = format_time(sum(track.duration or 0 for track in tracks))
        found = f"{len(tracks)} of {count(len(everything), 'song')}" if words else count(len(tracks), "song")
        main.border_subtitle = f"{found} · {length}" if everything else ""
        main.set_class(not tracks, "-empty")

    def tick(self) -> None:
        app, player = self.app, self.app.player
        track = app.playing
        if track and track.duration is None and player.duration:
            app.db.set_duration(track.id, player.duration)
            app.library_changed()
            track = app.playing
        self.query_one(NowPlaying).show(
            track,
            player.paused,
            int(player.position),
            player.duration or (track.duration if track else None),
            player.volume,
            app.queue.shuffle,
            app.queue.repeat,
            app.sleep_label(),
        )
        self.songs.update_progress(app.progress())
        app.tick()

    # --- find ---

    def action_find(self) -> None:
        self.find.add_class("-shown")
        self.find.focus()

    def action_clear_find(self) -> None:
        if self.find.has_class("-shown"):
            self.songs.focus()
            self.close_find()
            self.show_tracks()

    def close_find(self) -> None:
        with self.prevent(Input.Changed):
            self.find.value = ""
        self.find.remove_class("-shown")

    def on_input_changed(self) -> None:
        self.show_tracks()

    # --- selection ---

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if event.option_id in (None, Sidebar.NEW):
            return
        playlist_id = None if event.option_id == Sidebar.ALL else int(event.option_id)
        if playlist_id != self.playlist_id:
            self.open_playlist(playlist_id)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_id == Sidebar.NEW:
            self.new_playlist(self.open_playlist)
        else:
            self.songs.focus()

    def open_playlist(self, playlist_id: int | None) -> None:
        self.playlist_id = playlist_id
        self.app.db.set("last_playlist", playlist_id)
        self.close_find()
        self.reload()

    def new_playlist(self, then) -> None:
        def created(playlist_id: int | None) -> None:
            if playlist_id is not None:
                then(playlist_id)

        self.app.push_screen(
            FormDialog("New playlist", [("Name", "")], lambda values: self.app.db.create_playlist(values[0])), created
        )

    def current_track(self) -> Track | None:
        track_id = self.songs.track_id
        return None if track_id is None else self.app.db.track(track_id)

    def on_data_table_row_selected(self) -> None:
        track = self.current_track()
        if track is None:
            return
        if track.status == READY:
            self.app.start(track.id, self.playlist_id)
        elif track.status == ERROR:
            self.show_error(track)
        else:
            self.app.say(f"“{track.title}” is still downloading.")

    def show_error(self, track: Track) -> None:
        failed = [t.id for t in self.app.db.tracks() if t.status == ERROR]
        choices = [("Try again", [track.id])]
        if len(failed) > 1:
            choices.append((f"Retry all failed downloads ({len(failed)})", failed))
        choices.append(("Close", []))
        self.app.push_screen(
            ChoiceDialog("Download failed", choices, f"{track.label}\n\n{track.error}"),
            lambda ids: ids and self.app.retry(ids),
        )

    def action_retry(self) -> None:
        track = self.current_track()
        if track and track.status == ERROR:
            self.app.retry([track.id])
        elif track:
            self.app.say("There is nothing to retry for this song.")

    # --- playback ---

    def action_toggle_pause(self) -> None:
        if self.app.playing_id is None:
            self.on_data_table_row_selected()
        else:
            self.app.player.toggle_pause()

    def action_next(self) -> None:
        self.app.play_next()

    def action_previous(self) -> None:
        self.app.play_previous()

    def action_seek(self, seconds: int) -> None:
        self.app.player.seek(seconds)

    def action_volume(self, delta: int) -> None:
        self.app.set_volume(self.app.player.volume + delta)

    def action_shuffle(self) -> None:
        self.app.queue.set_shuffle(not self.app.queue.shuffle)

    def action_repeat(self) -> None:
        self.app.queue.cycle_repeat()

    def action_play_next(self) -> None:
        track = self.current_track()
        if track is None or self.on_sidebar():
            return
        if track.status != READY:
            self.app.say(f"“{track.title}” has not been downloaded yet.")
            return
        added = self.app.queue.play_next(track.id)
        self.app.say(f"“{track.title}” plays next." if added else f"“{track.title}” no longer plays next.")
        self.reload()

    def action_sleep(self) -> None:
        choices: list[tuple[str, Any]] = [(f"In {minutes} minutes", minutes) for minutes in SLEEP_MINUTES]
        choices.append(("After this song", AFTER_SONG))
        if self.app.sleep:
            choices.insert(0, ("Turn the timer off", 0))
        message = "Playback pauses when the time is up."
        self.app.push_screen(ChoiceDialog("Sleep timer", choices, message), self.app.set_sleep)

    # --- track and playlist actions ---

    def action_add(self) -> None:
        self.app.push_screen(AddDialog(Target(self.playlist_id, self.app.music_dir)))

    def on_sidebar(self) -> bool:
        return self.focused is self.sidebar

    def action_add_to_playlist(self) -> None:
        track = self.current_track()
        if track is None:
            return
        db = self.app.db
        inside = db.playlists_with(track.id)

        def add(playlist_id: int) -> None:
            name = db.playlist(playlist_id).name
            if db.add_to_playlist(playlist_id, track.id):
                self.app.say(f"Added “{track.title}” to {name}.")
            else:
                self.app.say(f"“{track.title}” is already in {name}.")
            self.app.library_changed()

        def chosen(choice: int | str | None) -> None:
            if choice == Sidebar.NEW:
                self.new_playlist(add)
            elif choice is not None:
                add(choice)

        choices = [(f"{p.name}  ✓" if p.id in inside else p.name, p.id) for p in db.playlists()]
        self.app.push_screen(
            ChoiceDialog("Add to which playlist?", [*choices, ("+ new playlist", Sidebar.NEW)], track.label), chosen
        )

    def action_edit(self) -> None:
        if self.on_sidebar():
            self.rename_playlist()
            return
        track = self.current_track()
        if track is None:
            return

        def save(values: list[str]) -> bool:
            title, artist = values
            if not title:
                raise ValueError("The title cannot be empty.")
            self.app.db.edit_track(track.id, title, artist)
            return True

        def saved(result: bool | None) -> None:
            if not result:
                return
            self.app.library_changed()
            # the download may have finished while the dialog was open, so read the record again
            current = self.app.db.track(track.id)
            if current and current.path and not write_tags(Path(current.path), current.title, current.artist):
                self.app.say("Saved, but the file's tags could not be written.", "warning")

        self.app.push_screen(FormDialog("Edit song", [("Title", track.title), ("Artist", track.artist)], save), saved)

    def rename_playlist(self) -> None:
        if self.playlist_id is None:
            return
        playlist = self.app.db.playlist(self.playlist_id)
        link = f"https://www.youtube.com/playlist?list={playlist.youtube_id}" if playlist.youtube_id else ""

        def save(values: list[str]) -> bool:
            name, url = values
            youtube_id = links.playlist_id(url)
            if url and youtube_id is None:
                raise ValueError("This is not a link to a YouTube playlist.")
            self.app.db.rename_playlist(playlist.id, name)
            self.app.db.follow(playlist.id, youtube_id)
            if youtube_id and youtube_id != playlist.youtube_id:
                self.app.say("Press u to get the songs of the YouTube playlist.")
            return True

        fields = [("Name", playlist.name), ("YouTube playlist to follow (link, optional)", link)]
        self.app.push_screen(FormDialog("Edit playlist", fields, save), self._changed)

    def action_update_followed(self) -> None:
        db = self.app.db
        if self.playlist_id is None:
            followed = [playlist for playlist in db.playlists() if playlist.youtube_id]
        else:
            followed = [playlist for playlist in [db.playlist(self.playlist_id)] if playlist.youtube_id]
        if followed:
            self.app.update_followed(followed)
        elif self.playlist_id is None:
            self.app.say("None of your playlists follows a YouTube playlist.")
        else:
            self.app.say("This playlist does not follow a YouTube playlist. Press Tab, then e to link one.")

    def _changed(self, result: object) -> None:
        if result:
            self.app.library_changed()

    def action_remove(self) -> None:
        if self.on_sidebar():
            self.delete_playlist()
            return
        track = self.current_track()
        if track is None:
            return
        if self.playlist_id is None:
            self.app.say("This is the whole library. Press D (Shift+d) to delete a song.")
            return
        self.app.db.remove_from_playlist(self.playlist_id, track.id)
        self.app.library_changed()

    def delete_playlist(self) -> None:
        if self.playlist_id is None:
            return
        playlist = self.app.db.playlist(self.playlist_id)

        def chosen(confirmed: bool | None) -> None:
            if confirmed:
                self.app.db.delete_playlist(playlist.id)
                self.open_playlist(None)

        self.app.push_screen(
            ChoiceDialog(
                f"Delete the playlist “{playlist.name}”?",
                [("Cancel", False), ("Delete playlist", True)],
                "The songs are not deleted, they stay under “All songs”.",
            ),
            chosen,
        )

    def action_delete(self) -> None:
        track = self.current_track()
        if track is None or self.on_sidebar():
            return
        choices = [("Cancel", None), ("Remove from the library, keep the file", "library")]
        if track.path and Path(track.path).exists():
            choices.append(("Permanently delete the file from disk", "file"))
            message = f"{track.label}\n{display_path(track.path)}"
        else:
            queued = track.status == QUEUED
            choices[1] = ("Cancel the download and remove" if queued else "Remove from the library", "library")
            message = track.label

        def chosen(choice: str | None) -> None:
            if choice:
                self.app.delete(track.id, with_file=choice == "file")

        self.app.push_screen(ChoiceDialog("Delete this song?", choices, message), chosen)

    def action_sort(self) -> None:
        db = self.app.db
        choices = [(label, (key, False)) for label, key in SORTS]
        choices += [(f"{label} (reversed)", (key, True)) for label, key in SORTS]

        def chosen(choice: tuple[str, bool] | None) -> None:
            if choice is None:
                return
            if self.playlist_id is None:
                db.library_sort = choice
            else:
                db.sort_playlist(self.playlist_id, *choice)
            self.app.library_changed()

        self.app.push_screen(ChoiceDialog("Sort by", choices), chosen)

    def action_move(self, delta: int) -> None:
        db = self.app.db
        if self.playlist_id is None:
            if not self.on_sidebar():
                self.app.say("Songs can only be moved by hand in playlists. Press o to sort this list.")
            return
        if self.on_sidebar():
            moved = db.move_playlist(self.playlist_id, delta)
        elif self.find.value.strip():
            self.app.say("Press Esc to see all songs before moving one.")
            return
        else:
            moved = self.songs.track_id is not None and db.move_track(self.playlist_id, self.songs.track_id, delta)
        if moved:
            self.app.library_changed()

    def action_settings(self, start: int = 0) -> None:
        db = self.app.db
        mp3 = db.get("audio_format", ORIGINAL) == MP3
        normalize = db.get("normalize", True)

        def chosen(choice: str | None) -> None:
            if choice == "format":
                db.set("audio_format", ORIGINAL if mp3 else MP3)
                self.action_settings(0)
            elif choice == "folder":
                self.app.push_screen(
                    FormDialog("Download folder", [("Folder", str(self.app.music_dir))], valid_folder), folder_chosen
                )
            elif choice == "normalize":
                self.app.set_normalize(not normalize)
                self.action_settings(2)
            elif choice == "theme":
                self.choose_theme()

        def folder_chosen(folder: Path | None) -> None:
            if folder:
                db.set("music_dir", str(folder))
            self.action_settings(1)

        choices = [
            (f"Download format: {'MP3' if mp3 else 'original (not re-encoded)'}", "format"),
            (f"Download folder: {display_path(self.app.music_dir)}", "folder"),
            (f"Play all songs equally loud: {'on' if normalize else 'off'}", "normalize"),
            (f"Theme: {label(self.app.theme)}", "theme"),
        ]
        message = "Press Enter to change. Format and folder apply to new downloads."
        self.app.push_screen(ChoiceDialog("Settings", choices, message, start), chosen)

    def choose_theme(self) -> None:
        before = self.app.theme

        def show(name: str) -> None:
            self.app.theme = name

        def chosen(name: str | None) -> None:
            self.app.theme = name or before
            self.app.db.set("theme", self.app.theme)
            self.action_settings(3)

        choices = [(label(name), name) for name in NAMES]
        self.app.push_screen(ChoiceDialog("Theme", choices, start=NAMES.index(before), preview=show), chosen)

    def action_help(self) -> None:
        self.app.push_screen(HelpDialog())


class HumApp(App):
    TITLE = "hum"
    CSS_PATH = "hum.tcss"
    ENABLE_COMMAND_PALETTE = False

    class TrackEnded(Message):
        def __init__(self, entry: int, error: str | None) -> None:
            super().__init__()
            self.entry = entry
            self.error = error

    class TrackChanged(Message):
        """A download changed a track's record."""

        def __init__(self, track_id: int) -> None:
            super().__init__()
            self.track_id = track_id

    class MediaCommand(Message):
        """A media key or the desktop's media controls were used."""

        def __init__(self, name: str, *arguments: Any) -> None:
            super().__init__()
            self.name = name
            self.arguments = arguments

    def __init__(
        self,
        db: Database,
        player_factory: Callable[..., Player] = Player,
        downloader_factory: Callable[..., Downloader] = Downloader,
        scanner_factory: Callable[..., LoudnessScanner] = LoudnessScanner,
        media_controls: Callable[..., Awaitable[Any]] | None = None,
    ) -> None:
        """media_controls connects to the desktop, see mpris.MediaControls.connect; None: not available."""
        super().__init__()
        self.db = db
        self.queue = PlayQueue()
        self.queue_source: int | None = None  # the playlist being played; None: All songs
        self.playing: Track | None = None
        self.sleep: float | str | None = None  # when to pause (monotonic time), AFTER_SONG or None
        self._failures = 0
        self._updating: set[int] = set()  # followed playlists being read from YouTube
        self._saved_at = 0.0
        self._connect_controls = media_controls
        self._controls: Any = None
        self._last_position = (0, 0.0, 0.0)  # entry, position, monotonic time
        self._player_factory = player_factory
        self.player = player_factory(
            lambda entry, error: self.post_message(self.TrackEnded(entry, error)), volume=db.get("volume", 80)
        )
        self.downloader = downloader_factory(
            db, CACHE_DIR / "downloads", lambda track_id: self.post_message(self.TrackChanged(track_id))
        )
        self.scanner = scanner_factory(db)
        self._last_error_shown = 0.0
        for theme in OWN:
            self.register_theme(theme)
        theme = db.get("theme", DEFAULT)
        self.theme = theme if theme in NAMES else DEFAULT
        self.main = MainScreen()

    def on_mount(self) -> None:
        self.push_screen(self.main)
        self.downloader.start()
        self.scanner.start()
        if self._connect_controls:
            self.run_worker(self._start_controls())

    def close(self) -> None:
        """Called after the UI has closed."""
        self.save_position()
        if self._controls:
            self._controls.close()
        self.downloader.stop()
        self.scanner.stop()
        self.player.close()
        self.db.close()

    def say(self, message: str, severity: str = "information") -> None:
        self.notify(message, severity=severity, markup=False)

    def action_help_quit(self) -> None:  # Ctrl+C
        self.say("Press q to quit.")

    def on_job_done(self, event: JobDone) -> None:
        event.then(event.result, event.error)

    def tick(self) -> None:
        """Called by the main screen a few times per second."""
        now = monotonic()
        if isinstance(self.sleep, float) and now >= self.sleep:
            self.sleep = None
            self._end_preview()
            self.pause()
            self.say("Sleep timer: playback is paused.")
        if now - self._saved_at >= SAVE_SECONDS:
            self.save_position()
        self._update_controls()

    # --- playback ---

    @property
    def playing_id(self) -> int | None:
        return self.playing.id if self.playing else None

    def _playable(self, playlist_id: int | None) -> list[int]:
        return [track.id for track in self.db.tracks(playlist_id) if track.status == READY]

    def start(self, track_id: int, playlist_id: int | None) -> None:
        """The user picked a track: queue its playlist and start playing."""
        self._failures = 0
        if track_id in self.queue.upcoming:
            self.queue.upcoming.remove(track_id)
        if self._play(track_id):
            self.queue_source = playlist_id
            self.queue.start(self._playable(playlist_id), track_id)

    def _play(self, track_id: int, position: float = 0.0, paused: bool = False) -> bool:
        track = self.db.track(track_id)
        if track is None or not track.path:
            return False
        if not Path(track.path).exists():
            self.say(f"“{track.title}” was not found on disk: {display_path(track.path)}", "error")
            if track.youtube_id:
                self.db.set_error(track.id, "The file was not found on disk.")
            self.library_changed()
            return False
        self.playing = track
        self.player.play(track.path, gain=self._gain(track), start=position, paused=paused)
        self.main.reload()
        return True

    def _gain(self, track: Track) -> float:
        return (track.gain or 0.0) if self.db.get("normalize", True) else 0.0

    def set_normalize(self, normalize: bool) -> None:
        self.db.set("normalize", normalize)
        if self.playing:
            self.player.gain = self._gain(self.db.track(self.playing.id) or self.playing)
        self.scanner.wake()

    def set_volume(self, volume: int) -> None:
        self.player.volume = volume
        self.db.set("volume", self.player.volume)

    def pause(self) -> None:
        if self.playing and not self.player.paused:
            self.player.toggle_pause()

    def new_player(self, on_end: Callable[[int, str | None], None]) -> Player:
        """Another player next to the main one; on_end is called on the UI thread."""

        def ended(entry: int, error: str | None) -> None:
            self.post_message(JobDone(lambda *_: on_end(entry, error), None, None))

        return self._player_factory(ended, volume=self.player.volume)

    def _end_preview(self) -> bool:
        """Silence a search result that is being listened to. Returns whether there was one."""
        return any(screen.silence() for screen in self.screen_stack if isinstance(screen, AddDialog))

    def play_next(self, finished: bool = False, paused: bool = False) -> None:
        for _ in range(len(self.queue) + 1):
            track_id = self.queue.next(finished)
            if track_id is None:
                break
            if self._play(track_id, paused=paused):
                return
        if finished:
            self.stop()

    def play_previous(self) -> None:
        for _ in range(len(self.queue) + 1):
            track_id = self.queue.previous()
            if track_id is None or self._play(track_id):
                return

    def stop(self) -> None:
        self.playing = None
        self.player.stop()
        self.save_position()
        self.main.reload()

    def save_position(self) -> None:
        """Remember the song and the position for the next start."""
        self._saved_at = monotonic()
        state = None
        if self.playing:
            state = {
                "track": self.playing.id,
                "playlist": self.queue_source,
                "position": round(self.player.position, 1),
            }
        if state != self.db.get("resume"):
            self.db.set("resume", state)

    def restore(self) -> None:
        """Called once the main screen is ready: load the last song where it left off, paused."""
        state = self.db.get("resume")
        track = self.db.track(state["track"]) if state else None
        if track and track.path and Path(track.path).exists():
            playlist_id = state["playlist"]
            if playlist_id is not None and self.db.playlist(playlist_id) is None:
                playlist_id = None
            self.queue_source = playlist_id
            self.queue.start(self._playable(playlist_id), track.id)
            self._play(track.id, state["position"], paused=True)
        else:
            self.main.reload()

    def on_hum_app_track_ended(self, event: TrackEnded) -> None:
        if event.entry != self.player.entry:
            return  # another track has started in the meantime
        if event.error is None:
            self._failures = 0
            sleep = self.sleep == AFTER_SONG
            if sleep:
                self.sleep = None
                self.say("Sleep timer: playback is paused.")
            self.play_next(finished=True, paused=sleep)
            return
        self._failures += 1
        self.say(f"{self.playing.label}: {event.error}", "error")
        if event.error == AUDIO_DEVICE_ERROR or self._failures >= MAX_FAILURES:
            self.stop()
        else:
            self.play_next(finished=self.queue.repeat != "one")

    # --- sleep timer ---

    def set_sleep(self, choice: int | str | None) -> None:
        """choice: minutes, AFTER_SONG, 0 to turn the timer off or None to leave it as it is."""
        if choice is not None:
            self.sleep = monotonic() + choice * 60.0 if isinstance(choice, int) and choice else choice or None

    def sleep_label(self) -> str:
        if isinstance(self.sleep, float):
            return f"{max(1, ceil((self.sleep - monotonic()) / 60))} min"
        return self.sleep or ""

    # --- media keys and desktop controls ---

    async def _start_controls(self) -> None:
        # without a session bus (for example over ssh) hum just works without them
        with contextlib.suppress(Exception):
            self._controls = await self._connect_controls(
                lambda name, *arguments: self.post_message(self.MediaCommand(name, *arguments)),
                lambda: self.player.position,
            )

    def _update_controls(self) -> None:
        if not self._controls:
            return
        from ..mpris import State

        player, track, now = self.player, self.playing, monotonic()
        self._controls.update(
            State(
                "Stopped" if track is None else "Paused" if player.paused else "Playing",
                track.id if track else None,
                track.title if track else "",
                track.artist if track else "",
                (player.duration or track.duration) if track else None,
                player.volume,
                self.queue.shuffle,
                self.queue.repeat,
            )
        )
        entry, position, at = self._last_position
        expected = position if player.paused else position + now - at
        if entry == player.entry and abs(player.position - expected) > 1:
            self._controls.seeked(player.position)
        self._last_position = (player.entry, player.position, now)

    def on_hum_app_media_command(self, event: MediaCommand) -> None:
        name, arguments = event.name, event.arguments
        if name == "quit":
            self.exit()
        elif name == "volume":
            self.set_volume(*arguments)
        elif name == "shuffle":
            self.queue.set_shuffle(*arguments)
        elif name == "repeat":
            (self.queue.repeat,) = arguments
        elif name == "seek":
            self.player.seek(*arguments)
        elif self._end_preview() and name in ("pause", "toggle_pause"):
            pass  # the main player is paused already
        elif name == "next":
            self.play_next()
        elif name == "previous":
            self.play_previous()
        elif name == "pause":
            self.pause()
        elif self.playing is None:
            self.main.on_data_table_row_selected()
        elif name == "toggle_pause" or self.player.paused:
            self.player.toggle_pause()

    # --- downloads ---

    @property
    def music_dir(self) -> Path:
        return Path(self.db.get("music_dir", str(DEFAULT_MUSIC_DIR)))

    def progress(self) -> dict[int, str]:
        """The "Download" column of the table."""

        def text(fraction: float | None) -> str:
            if fraction is None:
                return "waiting"
            return "converting" if fraction >= 1 else f"{int(fraction * 100)}%"

        return {track_id: text(fraction) for track_id, fraction in self.downloader.progress().items()}

    def download(self, videos: list[Video], target: Target) -> None:
        new, existing = self.downloader.add(videos, target.playlist_id, target.folder)
        name = "All songs" if target.playlist_id is None else self.db.playlist(target.playlist_id).name
        parts = [
            f"Downloading {count(new, 'song')} → {name}" if new else "",
            f"{count(existing, 'song')} already in your library" if existing else "",
        ]
        self.say(", ".join(part for part in parts if part) + ".")
        self.library_changed()

    def follow_new(self, title: str, youtube_id: str, videos: list[Video], folder: Path) -> None:
        """Download a YouTube playlist into a new playlist that follows it."""
        try:
            playlist_id = self.db.create_playlist(title)
        except InvalidName:  # taken, or the playlist has no name
            numbers = range(2, len(self.db.playlists()) + 3)
            taken = {sort_text(playlist.name) for playlist in self.db.playlists()}
            title = title.strip() or "YouTube"
            names = [title, *(f"{title} ({number})" for number in numbers)]
            playlist_id = self.db.create_playlist(next(name for name in names if sort_text(name) not in taken))
        self.db.follow(playlist_id, youtube_id)
        self.db.add_followed_videos(playlist_id, (video.id for video in videos))
        self.download(videos, Target(playlist_id, folder))
        self.main.open_playlist(playlist_id)

    def update_followed(self, playlists: list[Playlist]) -> None:
        """Look for new songs in the YouTube playlists that these follow."""
        playlists = [playlist for playlist in playlists if playlist.id not in self._updating]
        if not playlists:
            return
        self.say("Looking for new songs…")
        for playlist in playlists:
            self._updating.add(playlist.id)
            run_in_background(
                self,
                lambda youtube_id=playlist.youtube_id: youtube.fetch_playlist(youtube_id),
                lambda result, error, playlist=playlist: self._followed_fetched(playlist, result, error),
            )

    def _followed_fetched(self, before: Playlist, result: tuple[str, list[Video]] | None, error: Exception | None):
        self._updating.discard(before.id)
        playlist = self.db.playlist(before.id)
        if playlist is None or playlist.youtube_id != before.youtube_id:
            return  # deleted or linked to something else in the meantime
        if error is not None:
            self.say(f"{playlist.name}: {youtube.explain(error)}", "error")
            return
        known = self.db.followed_videos(playlist.id)
        new = [video for video in result[1] if video.id not in known]
        if not new:
            self.say(f"{playlist.name}: no new songs.")
            return

        def add(confirmed: bool | None = True) -> None:
            if confirmed and self.db.playlist(playlist.id):
                self.db.add_followed_videos(playlist.id, (video.id for video in new))
                self.download(new, Target(playlist.id, self.music_dir))

        if known:
            add()
        else:  # the first time this can be a lot
            choices = [(f"Add {count(len(new), 'song')}", True), ("Cancel", False)]
            self.push_screen(ChoiceDialog(f"Get the songs of “{result[0]}”?", choices, f"Into {playlist.name}"), add)

    def retry(self, track_ids: list[int]) -> None:
        for track_id in track_ids:
            self.downloader.retry(track_id)
        self.library_changed()

    def on_hum_app_track_changed(self, event: TrackChanged) -> None:
        self.library_changed()
        track = self.db.track(event.track_id)
        # if the connection drops the whole queue fails; do not show a notification for each
        if track and track.status == ERROR and monotonic() - self._last_error_shown > 5:
            self._last_error_shown = monotonic()
            self.say(f"“{track.title}” failed: {track.error}\nPress t on the song to try again.", "error")

    # --- library ---

    def library_changed(self) -> None:
        """Tracks or playlists changed: update the play queue and the screen."""
        if self.playing:
            self.playing = self.db.track(self.playing.id) or self.playing
            if self.queue_source is None or self.db.playlist(self.queue_source):
                self.queue.sync(self._playable(self.queue_source))
        self.scanner.wake()
        self.main.reload()

    def delete(self, track_id: int, with_file: bool) -> None:
        track = self.db.track(track_id)
        if track is None:
            return
        if track_id == self.playing_id:
            self.stop()  # Windows does not allow deleting an open file
        if with_file and track.path:
            try:
                Path(track.path).unlink(missing_ok=True)
            except OSError as error:
                self.say(f"The file could not be deleted: {error.strerror}", "error")
                return
        self.downloader.cancel(track_id)
        if track_id in self.queue.upcoming:
            self.queue.upcoming.remove(track_id)
        self.db.delete_track(track_id)
        self.library_changed()
