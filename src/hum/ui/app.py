"""The app and its main screen: connects the keys to the database and the player."""

from __future__ import annotations

import threading
from collections.abc import Awaitable, Callable
from math import ceil
from pathlib import Path
from time import monotonic
from typing import Any

from textual.app import App, ComposeResult
from textual.binding import Binding, BindingsMap
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.screen import Screen
from textual.widgets import Input, OptionList, Static

from .. import covers, links, m3u, youtube
from ..db import ERROR, QUEUED, READY, Database, InvalidName, Playlist, Track, sort_text
from ..downloader import Downloader
from ..library import update_tags
from ..loudness import LoudnessScanner
from ..paths import CACHE_DIR, DEFAULT_MUSIC_DIR, display_path, safe_filename
from ..player import AUDIO_DEVICE_ERROR, Player
from ..playqueue import PlayQueue
from ..youtube import MP3, ORIGINAL, Video
from .dialogs import (
    AddDialog,
    ChoiceDialog,
    FormDialog,
    HelpDialog,
    KeyDialog,
    QueueDialog,
    Target,
    valid_folder,
    valid_m3u,
)
from .jobs import JobDone, run_in_background
from .keys import ACTIONS, Keys
from .themes import DEFAULT, NAMES, OWN, label
from .widgets import (
    Cover,
    FindBox,
    NowPlaying,
    Shortcuts,
    Sidebar,
    SongTable,
    Visualizer,
    count,
    fit,
    format_time,
)

SORTS = [("Title", "title"), ("Artist", "artist"), ("Length", "duration"), ("Date added", "added")]
MAX_FAILURES = 3  # stop after this many files in a row fail to play
SLEEP_MINUTES = (15, 30, 45, 60, 90)
AFTER_SONG = "after this song"
SAVE_SECONDS = 5  # how often the position is saved for the next start
PREPARE_SECONDS = 15  # how long before the end of a song the next one is made ready
FADES = (0, 2, 4, 6, 8, 12)  # seconds of crossfade to choose from
RECOVER_SECONDS = 10  # how often to look whether missing files are back


class MainScreen(Screen):
    app: HumApp

    def __init__(self, keys: Keys) -> None:
        super().__init__()
        self._keys = keys
        self.playlist_id: int | None = None  # the open playlist; None: All songs
        self.tracks: list[Track] = []  # its tracks, whether the find box hides them or not
        self._own_bindings = self._bindings.copy()
        self.apply_keys()

    def apply_keys(self) -> None:
        """Use the shortcuts the user has chosen."""
        # not with App.set_keymap: there a key such as "h" for seeking would also work while typing
        keys = [*self._keys.bindings(), Binding("escape", "clear_find")]
        self._bindings = BindingsMap.merge([self._own_bindings, BindingsMap(keys)])

    def compose(self) -> ComposeResult:
        with Horizontal(id="body"):
            with Vertical(id="left"):
                yield Sidebar(id="sidebar")
                yield Cover(self.app.image_widget)
            with Vertical(id="main"):
                yield FindBox(placeholder="find by title or artist", id="find")
                yield SongTable(id="songs")
                yield Static(id="empty")
        yield Visualizer()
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
        self.cover = self.query_one(Cover)
        self.visualizer = self.query_one(Visualizer)
        self.visualizer.switch(self.app.db.get("visualizer", False))

    def on_resize(self) -> None:
        self.query_one(Cover).fit_screen()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # these keys have priority, but in the find box they belong to the text
        return not (action in ("seek", "move") and self.focused is self.find)

    # --- view ---

    def recolor(self, _theme: object) -> None:
        self.reload()
        self.query_one(Visualizer).refresh()
        self.show_hints()

    def show_hints(self) -> None:
        self.query_one(NowPlaying).refresh()
        self.query_one(Shortcuts).refresh()

    def reload(self) -> None:
        """Redraw the playlists and tracks from the database."""
        db, key = self.app.db, self.app.keys.label
        playlist = None if self.playlist_id is None else db.playlist(self.playlist_id)
        if playlist is None:
            self.playlist_id = None
        self.tracks = db.tracks(self.playlist_id)
        self.sidebar.show(len(self.tracks) if playlist is None else len(db.tracks()), db.playlists(), self.playlist_id)
        if self.tracks:
            empty = "Nothing matches.\n\nPress Esc to see all songs."
        elif playlist and playlist.youtube_id:
            empty = (
                f"This playlist is empty.\n\nPress {key('update')} to get the songs of the YouTube playlist it follows."
            )
        elif playlist:
            empty = f"This playlist is empty.\n\nPress {key('add')} to add songs,"
            empty += f"\nor press {key('add_to_playlist')} on a song in another list."
        else:
            empty = f"No songs yet.\n\nPress {key('add')} to add some."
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
        duration = player.duration  # read once: mpv's thread can change it at any time
        if track and track.duration is None and duration:
            app.db.set_duration(track.id, duration)
            app.library_changed()
            track = app.playing
        self.query_one(NowPlaying).show(
            track,
            player.paused,
            int(player.position),
            duration or (track.duration if track else None),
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

    def action_queue(self) -> None:
        self.app.push_screen(QueueDialog())

    def action_visualizer(self) -> None:
        on = not self.app.db.get("visualizer", False)
        self.app.db.set("visualizer", on)
        self.visualizer.switch(on)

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
            self.app.change_files(lambda: update_tags(self.app.db, track.id), written)

        def written(done: bool | None, _error: Exception | None) -> None:
            if not done:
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
                self.app.say(f"Press {self.app.keys.label('update')} to get the songs of the YouTube playlist.")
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
            edit = self.app.keys.label("edit")
            self.app.say(f"This playlist does not follow a YouTube playlist. Press Tab, then {edit} to link one.")

    def action_export(self) -> None:
        name = "All songs" if self.playlist_id is None else self.app.db.playlist(self.playlist_id).name
        tracks = list(self.tracks)
        if not tracks:
            self.app.say("There is nothing to export here.")
            return

        def save(path: Path) -> None:
            def saved(number: int | None, error: Exception | None) -> None:
                if number is None:
                    self.app.say(f"The file could not be written: {reason(error)}", "error")
                    return
                left_out = (
                    f" {count(len(tracks) - number, 'song')} without a file left out." if number < len(tracks) else ""
                )
                self.app.say(f"Saved {count(number, 'song')} to {display_path(path)}.{left_out}")

            self.app.change_files(lambda: m3u.write(path, name, tracks), saved)

        def chosen(path: Path | None) -> None:
            if path is None:
                return
            if not path.exists():
                save(path)
                return
            self.app.push_screen(
                ChoiceDialog("Replace the file?", [("Cancel", False), ("Replace", True)], display_path(path)),
                lambda confirmed: save(path) if confirmed else None,
            )

        proposed = self.app.music_dir / f"{safe_filename(name)}.m3u8"
        self.app.push_screen(FormDialog(f"Export “{name}”", [("m3u file", str(proposed))], valid_m3u), chosen)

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
            self.app.say(f"This is the whole library. Press {self.app.keys.label('delete')} to delete a song.")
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
                sort = self.app.keys.label("sort")
                self.app.say(f"Songs can only be moved by hand in playlists. Press {sort} to sort this list.")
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

    def action_settings(self, start: str = "format") -> None:
        app, db = self.app, self.app.db
        mp3 = db.get("audio_format", ORIGINAL) == MP3
        normalize = db.get("normalize", True)
        cover = db.get("cover", True)

        def chosen(choice: str | None) -> None:
            if choice == "format":
                db.set("audio_format", ORIGINAL if mp3 else MP3)
            elif choice == "folder":
                app.push_screen(
                    FormDialog("Download folder", [("Folder", str(app.music_dir))], valid_folder), folder_chosen
                )
                return
            elif choice == "normalize":
                app.set_normalize(not normalize)
            elif choice == "crossfade":
                self.choose_crossfade()
                return
            elif choice == "cover":
                db.set("cover", not cover)
                app.update_cover()
            elif choice == "keys":
                self.choose_keys()
                return
            elif choice == "theme":
                self.choose_theme()
                return
            else:
                return
            self.action_settings(choice)

        def folder_chosen(folder: Path | None) -> None:
            if folder:
                db.set("music_dir", str(folder))
            self.action_settings("folder")

        cover_state = "off" if not cover else "on" if app.image_widget else "unsupported by this terminal"
        choices = [
            (f"Download format: {'MP3' if mp3 else 'original (not re-encoded)'}", "format"),
            (f"Download folder: {display_path(app.music_dir)}", "folder"),
            (f"Play all songs equally loud: {'on' if normalize else 'off'}", "normalize"),
            (f"Crossfade between songs: {fade_label(app.crossfade)}", "crossfade"),
            (f"Thumbnail: {cover_state}", "cover"),
            ("Keyboard shortcuts…", "keys"),
            (f"Theme: {label(app.theme)}", "theme"),
        ]
        message = "Press Enter to change. Format and folder apply to new downloads."
        row = [value for _, value in choices].index(start)
        app.push_screen(ChoiceDialog("Settings", choices, message, row), chosen)

    def choose_crossfade(self) -> None:
        def chosen(seconds: int | None) -> None:
            if seconds is not None:
                self.app.db.set("crossfade", seconds)
            self.action_settings("crossfade")

        now = self.app.crossfade
        choices = [(fade_label(seconds), seconds) for seconds in FADES]
        start = FADES.index(now) if now in FADES else 0
        message = "The end of a song overlaps with the start of the next one. Without it, songs follow without a gap."
        self.app.push_screen(ChoiceDialog("Crossfade", choices, message, start), chosen)

    def choose_keys(self, start: int = 0) -> None:
        keys = self.app.keys
        choices: list[tuple[str, str | None]] = [
            (f"{fit(keys.label(*[action.id]), 12)}{action.label}{'  *' if action.id in keys.custom else ''}", action.id)
            for action in ACTIONS
        ]
        if keys.custom:
            choices.append(("Reset all to the defaults", "reset"))

        def chosen(action_id: str | None) -> None:
            if action_id is None:
                self.action_settings("keys")
            elif action_id == "reset":
                keys.reset()
                changed()
                self.choose_keys()
            else:
                row = [value for _, value in choices].index(action_id)
                name = next(action.label for action in ACTIONS if action.id == action_id)
                self.app.push_screen(KeyDialog(name), lambda key: pressed(action_id, row, key))

        def pressed(action_id: str, row: int, key: str | None) -> None:
            if key:
                other = keys.user_of(key)
                keys.change(action_id, key)
                changed()
                if other and other.id != action_id:
                    self.app.say(f"“{other.label}” now has {keys.label(other.id)}.")
            self.choose_keys(row)

        def changed() -> None:
            self.app.db.set("keys", keys.custom)
            self.apply_keys()
            self.show_hints()
            self.reload()

        message = "Press Enter, then the new key. * marks what you have changed."
        self.app.push_screen(ChoiceDialog("Keyboard shortcuts", choices, message, start), chosen)

    def choose_theme(self) -> None:
        before = self.app.theme

        def show(name: str) -> None:
            self.app.theme = name

        def chosen(name: str | None) -> None:
            self.app.theme = name or before
            self.app.db.set("theme", self.app.theme)
            self.action_settings("theme")

        choices = [(label(name), name) for name in NAMES]
        self.app.push_screen(ChoiceDialog("Theme", choices, start=NAMES.index(before), preview=show), chosen)

    def action_help(self) -> None:
        self.app.push_screen(HelpDialog())


def fade_label(seconds: int) -> str:
    return f"{seconds} seconds" if seconds else "off"


def reason(error: Exception | None) -> str:
    """An error from working with files, in short."""
    return getattr(error, "strerror", None) or str(error)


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
        image_widget: Any | None = None,
        load_cover: Callable[[Track], Any] = covers.load,
        cover_file: Callable[[Track], Path | None] = covers.as_file,
    ) -> None:
        """media_controls connects to the desktop, see mpris.MediaControls.connect; None: not available.

        image_widget shows pictures, see images.image_widget; None: the terminal cannot.
        """
        super().__init__()
        self.db = db
        self.keys = Keys(db.get("keys"))
        self.image_widget = image_widget
        self._load_cover = load_cover
        self._cover_file = cover_file
        self._art = ""  # address of the cover, for the desktop's media controls
        self._cover_of: int | None = None  # the track whose cover is shown or being loaded
        self.queue = PlayQueue()
        self.queue_source: int | None = None  # the playlist being played; None: All songs
        self.playing: Track | None = None
        self.sleep: float | str | None = None  # when to pause (monotonic time), AFTER_SONG or None
        self._failures = 0
        self._updating: set[int] = set()  # followed playlists being read from YouTube
        self._file_changes: list[threading.Thread] = []
        self._recovered_at = 0.0
        self._recovering = False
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
        self.main = MainScreen(self.keys)

    def on_mount(self) -> None:
        self.push_screen(self.main)
        self.downloader.start()
        self.scanner.start()
        if self._connect_controls:
            self.run_worker(self._start_controls())

    def close(self) -> None:
        """Called after the UI has closed."""
        self.save_position()
        for thread in self._file_changes:  # a file that is only half written would be broken
            thread.join()
        if self._controls:
            self._controls.close()
        self.downloader.stop()
        self.scanner.stop()
        self.player.close()
        self.db.close()

    def say(self, message: str, severity: str = "information") -> None:
        self.notify(message, severity=severity, markup=False)

    def action_help_quit(self) -> None:  # Ctrl+C
        self.say(f"Press {self.keys.label('quit')} to quit.")

    def on_job_done(self, event: JobDone) -> None:
        if self.is_running:  # not while closing: the widgets are gone then
            event.then(event.result, event.error)

    def change_files(self, work: Callable[[], Any], then: Callable[[Any, Exception | None], None]) -> None:
        """Like run_in_background, but quitting waits until the work is done."""
        self._file_changes = [thread for thread in self._file_changes if thread.is_alive()]
        self._file_changes.append(run_in_background(self, work, then))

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
        if now - self._recovered_at >= RECOVER_SECONDS:
            self._recovered_at = now
            self.recover()
        self._prepare_next()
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
        self.update_cover()
        return True

    @property
    def crossfade(self) -> int:
        return self.db.get("crossfade", 0)

    def _prepare_next(self) -> None:
        """Near the end of a song, tell the player what follows, so that there is no gap."""
        player = self.player
        duration = player.duration  # read once: mpv's thread can change it at any time
        if self.playing is None or duration is None:
            return
        track, fade = None, float(self.crossfade)
        if duration - player.position <= PREPARE_SECONDS + fade and self.sleep != AFTER_SONG:
            next_id = self.queue.peek(finished=True)
            track = None if next_id is None else self.db.track(next_id)
        if track is None or track.status != READY or not track.path or not Path(track.path).exists():
            player.prepare(None)
            return
        # at least a third of a short song is heard alone
        fade = min(fade, duration / 3, (track.duration or duration) / 3)
        player.prepare(track.path, gain=self._gain(track), fade=round(fade, 1))

    def play_from_queue(self, track_id: int, index: int, picked: bool) -> None:
        """The user picked an entry of the queue screen."""
        self._failures = 0
        if self._play(track_id):
            self.queue.jump(index, picked)
            self.main.reload()

    def update_cover(self) -> None:
        """Show the thumbnail or cover of the current song, also on the desktop; loaded in the background."""
        track = self.playing if self.db.get("cover", True) else None
        if track is None or not self.image_widget:
            self.main.cover.show(track and Cover.UNSUPPORTED)
        if track is None or not (self.image_widget or self._connect_controls):
            self._cover_of = None
            self._art = ""
            return
        if track.id == self._cover_of:
            return
        self._cover_of = track.id
        self._art = ""

        def work() -> tuple[Any, Path | None]:
            # one after the other, so that a thumbnail is downloaded only once
            image = self._load_cover(track) if self.image_widget else None
            return image, self._cover_file(track) if self._connect_controls else None

        def loaded(result: tuple[Any, Path | None] | None, _error: Exception | None) -> None:
            if self._cover_of == track.id and self.main.is_mounted:
                image, file = result or (None, None)
                self._art = file.as_uri() if file else ""
                if self.image_widget:
                    self.main.cover.show(image)

        run_in_background(self, work, loaded)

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
        # not the whole queue: if the folder is gone, for example with a USB stick, every file is missing
        for _ in range(min(MAX_FAILURES, len(self.queue) + 1)):
            track_id = self.queue.next(finished)
            if track_id is None:
                break
            if self._play(track_id, paused=paused):
                return
        if finished:
            self.stop()

    def play_previous(self) -> None:
        for _ in range(min(MAX_FAILURES, len(self.queue) + 1)):
            track_id = self.queue.previous()
            if track_id is None or self._play(track_id):
                return

    def stop(self) -> None:
        self.playing = None
        self.player.stop()
        self.save_position()
        self.main.reload()
        self.update_cover()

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
        if not self.is_running or event.entry != self.player.entry:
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
        try:
            self._controls = await self._connect_controls(
                lambda name, *arguments: self.post_message(self.MediaCommand(name, *arguments)),
                lambda: self.player.position,
            )
        except Exception:  # without a session bus (for example over ssh) hum just works without them
            self._connect_controls = None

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
                self._art,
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

    def new_playlist(self, title: str) -> int:
        """Create a playlist with this name, or with a number behind it if the name is taken."""
        try:
            return self.db.create_playlist(title)
        except InvalidName:
            numbers = range(2, len(self.db.playlists()) + 3)
            taken = {sort_text(playlist.name) for playlist in self.db.playlists()}
            title = title.strip() or "Playlist"
            names = [title, *(f"{title} ({number})" for number in numbers)]
            return self.db.create_playlist(next(name for name in names if sort_text(name) not in taken))

    def import_m3u(self, items: list[int | Video], target: Target, new_name: str | None) -> None:
        """Add tracks of the library and videos to download, in this order, to the target or a new playlist."""
        playlist_id = self.new_playlist(new_name) if new_name else target.playlist_id
        new = 0
        with self.db.transaction():
            for item in items:
                if isinstance(item, Video):
                    new += self.downloader.add([item], playlist_id, target.folder)[0]
                elif playlist_id is not None:
                    self.db.add_to_playlist(playlist_id, item)
        name = "All songs" if playlist_id is None else self.db.playlist(playlist_id).name
        downloads = f" Downloading {count(new, 'song')}." if new else ""
        self.say(f"Added {count(len(items), 'song')} → {name}.{downloads}")
        self.library_changed()
        if new_name:
            self.main.open_playlist(playlist_id)

    def follow_new(self, title: str, youtube_id: str, videos: list[Video], folder: Path) -> None:
        """Download a YouTube playlist into a new playlist that follows it."""
        playlist_id = self.new_playlist(title or "YouTube")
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
            track = self.db.track(track_id)
            if track and track.path and Path(track.path).exists():
                self.db.set_found(track_id)
            elif track:
                self.downloader.retry(track_id)
        self.library_changed()

    def recover(self) -> None:
        """Songs whose file was missing can be played again once it is back."""
        missing = self.db.missing_tracks()
        if not missing or self._recovering:
            return

        def found(track_ids: list[int] | None, _error: Exception | None) -> None:
            self._recovering = False
            if track_ids:
                with self.db.transaction():
                    for track_id in track_ids:
                        self.db.set_found(track_id)
                self.library_changed()

        self._recovering = True
        run_in_background(self, lambda: [track.id for track in missing if Path(track.path).exists()], found)

    def on_hum_app_track_changed(self, event: TrackChanged) -> None:
        if not self.is_running:
            return
        self.library_changed()
        track = self.db.track(event.track_id)
        # if the connection drops the whole queue fails; do not show a notification for each
        if track and track.status == ERROR and monotonic() - self._last_error_shown > 5:
            self._last_error_shown = monotonic()
            self.say(
                f"“{track.title}” failed: {track.error}\nPress {self.keys.label('retry')} on the song to try again.",
                "error",
            )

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
            self.stop()
        self.player.release()
        self.downloader.cancel(track_id)
        if not with_file or not track.path:
            self.db.delete_track(track_id)
            self._deleted(track_id)
            return

        def work() -> None:
            Path(track.path).unlink(missing_ok=True)
            self.db.delete_track(track_id)

        def done(_result: None, error: Exception | None) -> None:
            if error:
                self.say(f"The file could not be deleted: {reason(error)}", "error")
            else:
                self._deleted(track_id)

        self.change_files(work, done)

    def _deleted(self, track_id: int) -> None:
        if track_id == self.playing_id:  # started again while the file was being deleted
            self.stop()
        if track_id in self.queue.upcoming:
            self.queue.upcoming.remove(track_id)
        self.library_changed()
