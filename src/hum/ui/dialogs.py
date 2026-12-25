"""Dialogs. All of them return None when cancelled with Esc."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.cells import cell_len
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding, BindingsMap
from textual.containers import Vertical, VerticalScroll
from textual.content import Content
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Input, Label, OptionList, SelectionList, Static
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from .. import library, m3u, spotify, youtube
from ..links import Kind, parse
from ..paths import display_path
from ..player import AUDIO_DEVICE_ERROR
from ..youtube import PlaylistInfo, Video
from .jobs import JobDone, run_in_background
from .keys import RESERVED, key_label
from .widgets import Sidebar, color, count, fit, format_time

if TYPE_CHECKING:
    from ..player import Player
    from .app import HumApp


class Dialog(ModalScreen):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def action_cancel(self) -> None:
        self.dismiss(None)


class ChoiceDialog(Dialog):
    """Lets the user pick one of several choices; also used for confirmations."""

    def __init__(
        self,
        title: str,
        choices: Sequence[tuple[str, Any]],
        message: str = "",
        start: int = 0,
        preview: Callable[[Any], None] | None = None,
    ) -> None:
        """preview is called with the highlighted choice."""
        super().__init__()
        self._start = start
        self._preview = preview
        self._title = title
        self._message = message
        self._choices = choices

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self._title, classes="title", markup=False)
            if self._message:
                yield Static(self._message, classes="message", markup=False)
            yield OptionList(*(Option(Text(label)) for label, _ in self._choices))
            yield Label("Enter select · Esc cancel", classes="hint")

    def on_mount(self) -> None:
        self.query_one(OptionList).highlighted = self._start

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        if self._preview:
            self._preview(self._choices[event.option_index][1])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(self._choices[event.option_index][1])


class FormDialog(Dialog):
    """One or more text boxes; returns the result of save.

    save receives the values; if it raises ValueError, the message is shown and the dialog stays open.
    """

    def __init__(self, title: str, fields: Sequence[tuple[str, str]], save: Callable[[list[str]], Any]) -> None:
        super().__init__()
        self._title = title
        self._fields = fields
        self._save = save

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(self._title, classes="title", markup=False)
            for label, value in self._fields:
                yield Label(label, classes="field")
                yield Input(value)
            yield Label("", classes="problem", markup=False)
            hint = "Enter save · Esc cancel"
            yield Label(f"Tab next field · {hint}" if len(self._fields) > 1 else hint, classes="hint")

    def on_input_submitted(self) -> None:
        try:
            result = self._save([field.value.strip() for field in self.query(Input)])
        except ValueError as error:
            self.query_one(".problem", Label).update(str(error))
        else:
            self.dismiss(result)


# The keys are ids of actions, whose keys the user can change, or a text for those that are fixed.
HELP: list[tuple[str, list[tuple[tuple[str, ...] | str, str]]]] = [
    ("Songs", [
        (("add",), "add songs: link, search, file or folder"),
        (("find",), "find in this list, Esc shows all again"),
        ("Enter", "play (on a failed download: retry)"),
        (("play_next",), "play next, again to take it back"),
        (("add_to_playlist",), "add to another playlist"),
        (("edit",), "edit title and artist"),
        (("remove",), "remove from this playlist (keeps the file)"),
        (("delete",), "delete from the library or from disk"),
        (("retry",), "retry a failed download"),
        (("sort",), "sort"),
        (("move_up", "move_down"), "move up/down in the playlist"),
    ]),
    ("Playback", [
        (("pause",), "pause / resume"),
        (("next", "previous"), "next / previous"),
        (("seek_back", "seek_forward"), "seek 5 seconds"),
        (("louder", "quieter"), "volume"),
        (("shuffle",), "shuffle"),
        (("repeat",), "repeat: off, all, one song"),
        (("queue",), "queue: see and change what plays next"),
        (("sleep",), "sleep timer"),
        (("visualizer",), "visualizer"),
    ]),
    ("Search results", [
        ("Space", "select"),
        ("p", "listen without downloading, again to stop"),
        ("← →", "seek 10 seconds while listening"),
        ("Ctrl+L", "search for playlists instead of songs"),
    ]),
    ("Playlists (left side)", [
        ("Tab", "switch between playlists and songs"),
        (("edit",), "rename, or follow a YouTube playlist"),
        (("update",), "get new songs of a followed playlist (↻)"),
        (("export",), "save as an m3u file"),
        (("remove",), "delete the playlist (keeps the songs)"),
        (("move_up", "move_down"), "move the playlist"),
    ]),
    ("General", [
        (("settings",), "settings: downloads, sound, thumbnail, keys, theme"),
        (("help",), "this help"),
        (("quit",), "quit"),
    ]),
]  # fmt: skip


@dataclass(frozen=True)
class Target:
    """Where added songs go."""

    playlist_id: int | None  # None: library only
    folder: Path


class Endless:
    """Mixed into a list whose later entries are loaded when they come into view."""

    NEAR = 6  # rows before the end at which more results are needed

    class NearEnd(Message):
        """The last results are coming into view."""

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        if new_value > old_value and new_value >= self.max_scroll_y - self.NEAR:
            self.post_message(self.NearEnd())

    def watch_highlighted(self, highlighted: int | None) -> None:
        super().watch_highlighted(highlighted)
        if highlighted is not None and highlighted >= self.option_count - self.NEAR:
            self.post_message(self.NearEnd())

    def action_cursor_down(self) -> None:
        # stay on the last result instead of jumping back to the first while more are loading
        rest = self.options[(self.highlighted or 0) + 1 :]
        if self.highlighted is None or any(not option.disabled for option in rest):
            super().action_cursor_down()

    def action_new_search(self) -> None:
        self.screen.query_one(Input).focus()


class PlaylistResults(Endless, OptionList):
    """Playlists found on YouTube."""

    BINDINGS = [Binding("slash", "new_search")]


class ResultList(Endless, SelectionList[Video]):
    """Videos found on YouTube."""

    BINDINGS = [
        Binding("enter", "submit"),
        Binding("slash", "new_search"),
        Binding("p", "listen"),
        Binding("left", "screen.seek(-10)"),
        Binding("right", "screen.seek(10)"),
    ]

    class Submitted(Message):
        def __init__(self, videos: list[Video]) -> None:
            super().__init__()
            self.videos = videos

    class Listen(Message):
        def __init__(self, video: Video) -> None:
            super().__init__()
            self.video = video

    def current(self) -> Video | None:
        if self.highlighted is None:
            return None
        option = self.get_option_at_index(self.highlighted)
        return None if option.disabled else option.value

    def action_submit(self) -> None:
        current = self.current()
        videos = self.selected or ([current] if current else [])
        if videos:
            self.post_message(self.Submitted(videos))

    def action_listen(self) -> None:
        if video := self.current():
            self.post_message(self.Listen(video))

    def after(self, video: Video) -> Video | None:
        """The next result that can be played."""
        videos = [option.value for option in self.options if not option.disabled]
        position = videos.index(video) + 1 if video in videos else len(videos)
        return videos[position] if position < len(videos) else None


class AddDialog(Dialog):
    """The "/" dialog: a single box for a link, a search or a file path."""

    BINDINGS = [
        Binding("ctrl+t", "change_target", priority=True),
        Binding("ctrl+l", "switch_kind", priority=True),
    ]
    RESULT_HINT = "p listen · Enter download · Ctrl+L playlists · / search"
    PLAYLIST_HINT = "Enter open · Ctrl+L songs · / search · Esc close"
    PAGE = 20  # results loaded at a time
    INPUT_HINT = "Enter search or add · Ctrl+L {other} · Ctrl+T target · Esc close"

    app: HumApp

    def __init__(self, target: Target) -> None:
        super().__init__()
        self.target = target
        self._job = 0
        self._finding = False  # looking for the songs of a Spotify playlist
        self._playlists = False  # search for playlists instead of videos
        self._searched = ""  # the text of the last search
        # where more results come from; None: there are no more
        self._results: Iterator[Video] | Iterator[PlaylistInfo] | None = None
        self._loading_more = False
        self._listener: Player | None = None  # separate from the main player, which only pauses
        self._listening: Video | None = None
        self._interrupted = False  # the main player was playing and has to go on afterwards
        # addresses to listen to, by video id; also of the result after the current one
        self._streams: dict[str, Future[tuple[str, dict[str, str]]]] = {}

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide"):
            yield Label("Add songs", classes="title")
            yield Input(placeholder="Song name, YouTube or Spotify link, or path of a file, folder or m3u")
            yield Label("", id="target", markup=False)
            yield Label("", id="status", markup=False)
            yield ResultList()
            yield PlaylistResults()
            yield Label("", id="hint", classes="hint")

    def on_mount(self) -> None:
        self._hide_results()
        self._show_target()
        self.set_interval(0.5, self._show_listening)

    def on_unmount(self) -> None:
        self._listening, listening = None, self._listening
        if listening:
            self._resume_main_player()
        if self._listener:
            self._listener.close()

    # --- background jobs ---

    def _background(self, status: str, work: Callable[[], Any], then: Callable[[Any], None]) -> None:
        """Run work on its own thread; the result is dropped if another job starts meanwhile."""
        self._job += 1
        job = self._job
        self._say(status)

        def done(result: Any, error: Exception | None) -> None:
            if job != self._job or self not in self.app.screen_stack:
                return
            self._say("")
            if error is not None:
                self._stop_listening()
                self._say(youtube.explain(error), error=True)
            else:
                then(result)

        run_in_background(self.app, work, done)

    def _say(self, message: str, error: bool = False) -> None:
        status = self.query_one("#status", Label)
        status.update(message)
        status.set_class(error, "problem")

    # --- target ---

    def _target_name(self) -> str:
        playlist_id = self.target.playlist_id
        return "All songs" if playlist_id is None else self.app.db.playlist(playlist_id).name

    def _show_target(self) -> None:
        self.query_one("#target", Label).update(
            f"Target (Ctrl+T): {self._target_name()}  ·  Folder: {display_path(self.target.folder)}"
        )

    def action_change_target(self) -> None:
        def set_target(playlist_id: int | None, folder: Path) -> None:
            self.target = Target(playlist_id, folder)
            self._show_target()

        def chosen(choice: tuple[str, int | None] | None) -> None:
            if choice is None:
                return
            kind, playlist_id = choice
            if kind == "list":
                set_target(playlist_id, self.target.folder)
            elif kind == Sidebar.NEW:
                self.app.push_screen(
                    FormDialog("New playlist", [("Name", "")], lambda values: self.app.db.create_playlist(values[0])),
                    created,
                )
            else:
                self.app.push_screen(
                    FormDialog("Download folder", [("Folder", str(self.target.folder))], valid_folder),
                    lambda folder: folder and set_target(self.target.playlist_id, folder),
                )

        def created(playlist_id: int | None) -> None:
            if playlist_id is not None:
                self.app.library_changed()
                set_target(playlist_id, self.target.folder)

        choices: list[tuple[str, Any]] = [("All songs (no playlist)", ("list", None))]
        choices += [(p.name, ("list", p.id)) for p in self.app.db.playlists()]
        choices += [("+ new playlist", (Sidebar.NEW, None)), ("Change folder…", ("folder", None))]
        self.app.push_screen(ChoiceDialog("Add to", choices), chosen)

    # --- input ---

    def on_input_submitted(self, event: Input.Submitted) -> None:
        query = parse(event.value)
        self._job += 1  # the result of a running search is no longer wanted
        self._stop_listening()
        self._say("")
        self._hide_results()
        if query.kind is Kind.VIDEO:
            self._download([Video(query.value)])
        elif query.kind is Kind.PLAYLIST:
            self._read_playlist(query.value)
        elif query.kind is Kind.SPOTIFY:
            self._background("Reading from Spotify…", lambda: spotify.fetch(query.value), self._find_songs)
        elif query.kind is Kind.PATH:
            path = Path(query.value).expanduser()
            if path.suffix.lower() in m3u.SUFFIXES and path.is_file():
                self._add_m3u(path)
            else:
                self._add_path(path)
        elif query.kind is Kind.SEARCH:
            self._start_search(query.value)
        elif query.kind is Kind.UNSUPPORTED:
            self._say(query.value, error=True)

    def _download(self, videos: list[Video]) -> None:
        self.app.download(videos, self.target)
        self.dismiss(None)

    def _confirm_playlist(self, youtube_id: str, result: tuple[str, list[Video]]) -> None:
        title, videos = result
        if not videos:
            self._say("There is nothing to download in this playlist.", error=True)
            return
        known = len(self.app.db.known_youtube_ids(video.id for video in videos))
        new = len(videos) - known
        message = f"The playlist has {count(len(videos), 'song')}"
        message += f", {known} already in your library." if known else "."
        choices = [
            (f"Download {count(new, 'song')}" if new else "Add to the target playlist", "download"),
            ("Download into a new playlist that follows this one", "follow"),
            ("Cancel", None),
        ]

        def chosen(choice: str | None) -> None:
            if choice == "download":
                self._download(videos)
            elif choice == "follow":
                self.app.follow_new(title, youtube_id, videos, self.target.folder)
                self.dismiss(None)

        heading = f"“{title}”: {count(new, 'song')} to download" if new else f"“{title}”: nothing new"
        self.app.push_screen(ChoiceDialog(heading, choices, message), chosen)

    # --- Spotify and m3u ---

    def _find_songs(self, result: tuple[str, list[spotify.Song]]) -> None:
        """Look for the songs of a Spotify playlist on YouTube."""
        name, songs = result
        if not songs:
            self._say("There are no songs in this playlist.", error=True)
            return
        job = self._job + 1  # the one that _background starts below

        def cancelled() -> bool:
            return job != self._job or not self.is_attached

        def progress(done: int) -> None:
            self.app.post_message(JobDone(lambda *_: show(done), None, None))

        def show(done: int) -> None:
            if not cancelled() and self._finding:
                self._say(f"Looking for the songs of “{name}” on YouTube… {done} of {len(songs)}")

        def found(result: tuple[list[Video], list[spotify.Song]]) -> None:
            self._finding = False
            self._confirm_spotify(name, len(songs), *result)

        self._finding = True
        self._background(
            f"Looking for the songs of “{name}” on YouTube…",
            lambda: spotify.find(songs, progress, cancelled),
            found,
        )

    def _confirm_spotify(self, name: str, total: int, videos: list[Video], missing: list[spotify.Song]) -> None:
        if not videos:
            self._say("None of the songs were found on YouTube.", error=True)
            return
        known = len(self.app.db.known_youtube_ids(video.id for video in videos))
        lines = [f"{known} of them already in your library."] if known else []
        if missing:
            lines.append("Not found: " + shortened([song.label for song in missing]))
        if total >= spotify.LIMIT:
            lines.append(f"Without an account Spotify only shows the first {spotify.LIMIT} songs of a playlist.")

        def chosen(choice: str | None) -> None:
            if choice == "new":
                playlist_id = self.app.new_playlist(name)
                self.app.download(videos, Target(playlist_id, self.target.folder))
                self.app.main.open_playlist(playlist_id)
                self.dismiss(None)
            elif choice == "target":
                self._download(videos)

        self.app.push_screen(
            ChoiceDialog(
                f"“{name}”: found {len(videos)} of {count(total, 'song')}",
                [
                    ("Download into a new playlist", "new"),
                    (f"Download to {self._target_name()}", "target"),
                    ("Cancel", None),
                ],
                "\n".join(lines),
            ),
            chosen,
        )

    def _add_m3u(self, path: Path) -> None:
        def work() -> tuple[str, list[int | Video], list[str], int]:
            name, entries, skipped = m3u.read(path)
            items: list[int | Video] = []
            missing = []
            for entry in entries:
                if entry.youtube_id:
                    items.append(Video(entry.youtube_id, entry.title, duration=entry.duration))
                elif entry.path.is_file() and library.find_audio(entry.path):
                    library.import_files(self.app.db, [entry.path])
                    items.append(self.app.db.track_by_path(entry.path.resolve()).id)
                else:
                    missing.append(entry.path.name)
            return name, items, missing, skipped

        def read(result: tuple[str, list[int | Video], list[str], int]) -> None:
            name, items, missing, skipped = result
            self.app.library_changed()
            if not items:
                self._say("None of the songs in this file were found.", error=True)
                return
            videos = sum(isinstance(item, Video) for item in items)
            lines = [f"{count(videos, 'song')} from YouTube, downloaded if not in your library."] if videos else []
            if missing:
                lines.append(f"Not found: {shortened(missing)}")
            if skipped:
                lines.append(f"{count(skipped, 'link')} to other sites left out.")
            choices = [
                (f"Into a new playlist “{name}”", "new"),
                (f"Add to {self._target_name()}", "target"),
                ("Cancel", None),
            ]

            def chosen(choice: str | None) -> None:
                if choice:
                    self.app.import_m3u(items, self.target, name if choice == "new" else None)
                    self.dismiss(None)

            self.app.push_screen(ChoiceDialog(f"Import {count(len(items), 'song')}", choices, "\n".join(lines)), chosen)

        self._background("Reading the playlist…", work, read)

    # --- search results ---

    def _start_search(self, text: str) -> None:
        self._searched = text
        search = youtube.search_playlists if self._playlists else youtube.search

        def first_page() -> tuple[Iterator, list]:
            results = iter(search(text))
            return results, list(islice(results, self.PAGE))

        self._background("Searching…", first_page, self._show_playlists if self._playlists else self._show_results)

    def action_switch_kind(self) -> None:
        """Search for playlists instead of songs, or the other way round."""
        showing = self.query_one(ResultList).display or self.query_one(PlaylistResults).display
        self._playlists = not self._playlists
        self._job += 1
        self._stop_listening()
        self._say("")
        self._hide_results()
        if showing:
            self.query_one(Input).focus()
            self._start_search(self._searched)

    def _hide_results(self) -> None:
        self._results = None
        self._loading_more = False
        self.query_one(ResultList).display = False
        self.query_one(PlaylistResults).display = False
        self.query_one(".title", Label).update("Add playlists" if self._playlists else "Add songs")
        other = "songs" if self._playlists else "playlists"
        self.query_one("#hint", Label).update(self.INPUT_HINT.format(other=other))

    def _show_playlists(self, found: tuple[Iterator[PlaylistInfo], list[PlaylistInfo]]) -> None:
        more, playlists = found
        if not playlists:
            self._say("No results.")
            return
        results = self.query_one(PlaylistResults)
        results.clear_options()
        self._add_playlists(playlists)
        self._results = more if len(playlists) == self.PAGE else None
        results.display = True
        results.highlighted = 0
        results.focus()
        self.query_one("#hint", Label).update(self.PLAYLIST_HINT)

    def _add_playlists(self, playlists: list[PlaylistInfo]) -> None:
        # minus the dialog's edges, the padding of an option and the gaps between columns
        width = self.query_one(".dialog").content_size.width - 4 - 2 - 2 - 9
        title_width = width * 2 // 3
        rows = []
        for playlist in playlists:
            songs = count(playlist.count, "song") if playlist.count else ""
            row = Text.assemble(
                fit(playlist.title, title_width),
                "  ",
                (fit(playlist.channel, width - title_width), "dim"),
                f"  {songs:>9}",
            )
            rows.append(Option(row, id=playlist.id))
        self.query_one(PlaylistResults).add_options(rows)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if isinstance(event.option_list, PlaylistResults):
            self._read_playlist(event.option_id)

    def _read_playlist(self, playlist_id: str) -> None:
        self._background(
            "Reading the playlist…",
            lambda: youtube.fetch_playlist(playlist_id),
            lambda result: self._confirm_playlist(playlist_id, result),
        )

    def _show_results(self, found: tuple[Iterator[Video], list[Video]]) -> None:
        more, videos = found
        if not videos:
            self._say("No results.")
            return
        results = self.query_one(ResultList)
        results.clear_options()
        if self._add_results(videos):
            self._say("✓ already in your library")
        self._results = more if len(videos) == self.PAGE else None
        results.display = True
        results.highlighted = 0
        results.focus()
        self._show_result_hint(0)

    def on_endless_near_end(self) -> None:
        results = self._results
        if results is None or self._loading_more:
            return
        self._loading_more = True
        if not self._listening:
            self._say("Loading more results…")

        add = self._add_playlists if self._playlists else self._add_results

        def done(found: list | None, error: Exception | None) -> None:
            if self._results is not results or self not in self.app.screen_stack:
                return  # another search has started or the dialog is closed
            self._loading_more = False
            if not self._listening:
                self._say(youtube.explain(error) if error else "", error=error is not None)
            if found:
                add(found)
            if not found or len(found) < self.PAGE:
                self._results = None

        # not with _background: listening to a result meanwhile must not cancel this
        run_in_background(self.app, lambda: list(islice(results, self.PAGE)), done)

    def _add_results(self, videos: list[Video]) -> bool:
        """Append to the list. Returns whether any of them is in the library."""
        rows = []
        known = self.app.db.known_youtube_ids(video.id for video in videos)
        # minus the dialog's edges, the check box and the gaps between columns
        width = self.query_one(".dialog").content_size.width - 6 - 2 - 2 - 8 - 2
        title_width = width * 3 // 5
        for video in videos:
            length = "live" if video.live else format_time(video.duration)
            row = Content.assemble(
                fit(video.title, title_width),
                "  ",
                (fit(video.channel, width - title_width), "dim"),
                f"  {length:>8}",
                " ✓" if video.id in known else "  ",
            )
            rows.append(Selection(row, video, disabled=video.live))
        self.query_one(ResultList).add_options(rows)
        return bool(known)

    def on_selection_list_selected_changed(self, event: SelectionList.SelectedChanged) -> None:
        self._show_result_hint(len(event.selection_list.selected))

    def _show_result_hint(self, selected: int) -> None:
        start = f"{selected} selected" if selected else "Space select"
        self.query_one("#hint", Label).update(f"{start} · {self.RESULT_HINT}")

    def on_result_list_submitted(self, event: ResultList.Submitted) -> None:
        self._download(event.videos)

    # --- listening without downloading ---

    def on_result_list_listen(self, event: ResultList.Listen) -> None:
        if event.video == self._listening:
            self._job += 1  # it may still be loading
            self._stop_listening()
            return
        self._stop_listening()
        self._listening = event.video
        if self.app.playing and not self.app.player.paused:
            self._interrupted = True
            self.app.player.toggle_pause()
        stream = self._stream(event.video)
        if stream.done() and not stream.exception():
            self._job += 1  # a stream loaded earlier is no longer wanted
            self._start_listening(stream.result())
        else:
            self._background(f"Loading “{event.video.title}”…", stream.result, self._start_listening)

    def _stream(self, video: Video) -> Future[tuple[str, dict[str, str]]]:
        """The address of a video, which may still be on its way."""
        known = self._streams.get(video.id)
        if known and not (known.done() and known.exception()):
            return known
        future = self._streams[video.id] = Future()

        def load() -> None:
            try:
                future.set_result(youtube.stream(video.id))
            except Exception as error:
                future.set_exception(error)

        threading.Thread(target=load, daemon=True).start()
        return future

    def _start_listening(self, stream: tuple[str, dict[str, str]]) -> None:
        if self._listener is None:
            self._listener = self.app.new_player(self._listening_ended)
        address, headers = stream
        self._listener.volume = self.app.player.volume
        self._listener.play(address, headers=headers)
        self._show_listening()
        # get the next result ready meanwhile, so that p starts it at once
        if following := self.query_one(ResultList).after(self._listening):
            self._stream(following)

    def _show_listening(self) -> None:
        if self._listener and self._listener.entry is not None and self._listening:
            time = f"{format_time(self._listener.position)} / {format_time(self._listening.duration)}"
            status = self.query_one("#status", Label)
            self._say(fit(f"▶ {time}  {self._listening.title}", status.size.width or 60).rstrip())

    def _listening_ended(self, entry: int, error: str | None) -> None:
        if self._listener and entry == self._listener.entry:
            if error and self._listening:
                self._streams.pop(self._listening.id, None)  # ask for a new address the next time
            self._stop_listening()
            if error == AUDIO_DEVICE_ERROR:
                self._say(error, error=True)
            elif error:
                self._say("This video could not be played. Press p to try again.", error=True)

    def _stop_listening(self) -> None:
        if self._listening is None:
            return
        self._listening = None
        if self._listener:
            self._listener.stop()
        self._say("")
        self._resume_main_player()

    def _resume_main_player(self) -> None:
        if self._interrupted and self.app.player.paused:
            self.app.player.toggle_pause()
        self._interrupted = False

    def silence(self) -> bool:
        """Stop listening and leave the main player paused. Returns whether there was anything to stop."""
        if self._listening is None:
            return False
        self._job += 1  # it may still be loading
        self._interrupted = False
        self._stop_listening()
        return True

    def action_seek(self, seconds: int) -> None:
        if self._listener:
            self._listener.seek(seconds)

    # --- local files ---

    def _add_path(self, path: Path) -> None:
        if not path.exists():
            self._say(f"Not found: {display_path(path)}", error=True)
            return

        def found(files: list[Path]) -> None:
            if not files:
                self._say("No supported audio files here.", error=True)
            elif path.is_file():
                add(True)
            else:
                self.app.push_screen(
                    ChoiceDialog(
                        f"Add {count(len(files), 'audio file')}?",
                        [("Add", True), ("Cancel", False)],
                        f"{display_path(path)}\nThe files are not copied, they are played from where they are.",
                    ),
                    add,
                )

        def add(confirmed: bool | None) -> None:
            if confirmed:
                self._background(
                    "Adding…",
                    lambda: library.import_files(self.app.db, library.find_audio(path), self.target.playlist_id),
                    added,
                )

        def added(counts: tuple[int, int]) -> None:
            new, existing = counts
            parts = [
                f"Added {count(new, 'file')}" if new else "",
                f"{count(existing, 'file')} already in your library" if existing else "",
            ]
            self.app.say(", ".join(part for part in parts if part) + ".")
            self.app.library_changed()
            self.dismiss(None)

        self._background("Scanning files…", lambda: library.find_audio(path), found)


def shortened(names: list[str], most: int = 4) -> str:
    """The first few names and how many there are besides."""
    shown = ", ".join(names[:most])
    return f"{shown} and {len(names) - most} more" if len(names) > most else shown


def valid_m3u(values: list[str]) -> Path:
    if not values[0]:
        raise ValueError("The path cannot be empty.")
    path = Path(values[0]).expanduser()
    if not path.is_absolute():
        raise ValueError("Enter a full path, for example ~/Music/list.m3u8.")
    if path.suffix.lower() not in m3u.SUFFIXES:
        path = path.with_name(f"{path.name}.m3u8")
    valid_folder([str(path.parent)])
    return path


def valid_folder(values: list[str]) -> Path:
    if not values[0]:
        raise ValueError("The folder cannot be empty.")
    folder = Path(values[0]).expanduser()
    if not folder.is_absolute():
        raise ValueError("Enter a full path, for example ~/Music.")
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise ValueError(f"This folder cannot be used: {error.strerror}") from None
    return folder


class HelpDialog(Dialog):
    BINDINGS = [("question_mark,q", "cancel", "Close")]

    def compose(self) -> ComposeResult:
        text = Text()
        for index, (section, keys) in enumerate(HELP):
            text.append("\n" if index else "").append(f"{section}\n", style=f"bold {color(self, 'primary')}")
            for key, description in keys:
                shown = (
                    key if isinstance(key, str) else self.app.keys.label(*key).replace("Shift+↑ Shift+↓", "Shift+↑ ↓")
                )
                text.append(f"  {fit(shown, max(11, cell_len(shown) + 1))}").append(f"{description}\n")
        text.rstrip()
        with VerticalScroll(classes="dialog"):
            yield Static(text)


class KeyDialog(Dialog):
    """Waits for a key and returns its name."""

    def __init__(self, label: str) -> None:
        super().__init__()
        self._label = label

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(f"New key for “{self._label}”", classes="title", markup=False)
            yield Static("Press the key you want to use. If another action has it, the two are swapped.")
            yield Label("", classes="problem", markup=False)
            yield Label("Esc cancel", classes="hint")

    def on_key(self, event: events.Key) -> None:
        event.stop()
        event.prevent_default()
        if event.key == "escape":
            self.dismiss(None)
        elif event.key in RESERVED or "," in event.key:
            self.query_one(".problem", Label).update(f"{key_label(event.key)} cannot be used.")
        else:
            self.dismiss(event.key)


class QueueList(OptionList):
    """The entries keep their place in the queue as (track id, index, picked) in rows."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[tuple[int, int, bool]] = []


class QueueDialog(Dialog):
    """What plays next. The picked songs (») come first and can be moved."""

    MOST = 300  # entries shown

    app: HumApp

    def __init__(self) -> None:
        super().__init__()
        self._shown: tuple | None = None

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide"):
            yield Label("Queue", classes="title")
            yield Label("", id="status", markup=False)
            yield QueueList()
            yield Label("", id="hint", classes="hint")

    def on_mount(self) -> None:
        keys = self.app.keys
        own = [
            Binding(keys["queue"], "cancel"),
            Binding(keys["play_next"], "pick"),
            Binding(keys["move_up"], "move(-1)", priority=True),
            Binding(keys["move_down"], "move(1)", priority=True),
        ]
        self._bindings = BindingsMap.merge([self._bindings, BindingsMap(own)])
        move = keys.label("move_up", "move_down").replace("Shift+↑ Shift+↓", "Shift+↑↓")
        self.query_one("#hint", Label).update(
            f"Enter play · {keys.label('play_next')} pick or take back » · {move} move » · Esc close"
        )
        self.list = self.query_one(QueueList)
        self.call_after_refresh(self.update)  # the width is not known before
        self.set_interval(0.5, self.update)

    def on_resize(self) -> None:
        self._shown = None
        self.call_after_refresh(self.update)

    def update(self) -> None:
        """Show the queue as it is now; it moves on while the dialog is open."""
        app, queue = self.app, self.app.queue
        following = queue.following()
        state = (app.playing_id, queue.repeat, queue.shuffle, tuple(queue.upcoming), tuple(following))
        if state == self._shown:
            return
        self._shown = state
        if app.playing:
            status = f"Now: {app.playing.label}"
            if queue.repeat == "one":
                status += "  ·  this song repeats, the queue goes on with the next key"
        else:
            status = "Nothing is playing."
        self.query_one("#status", Label).update(status)

        rows = [(track_id, index, True) for index, track_id in enumerate(queue.upcoming)]
        rows += [(track_id, index, False) for index, track_id in enumerate(following)]
        tracks = {track.id: track for track in app.db.tracks()}
        rows = [row for row in rows if row[0] in tracks]
        more = len(rows) - self.MOST
        self.list.rows = rows[: self.MOST]
        # minus the dialog's edges, the padding of an option, the mark and the gaps
        width = self.query_one(".dialog").content_size.width - 2 - 2 - 2 - 8 - 2
        title_width = width * 3 // 5
        options = []
        for track_id, _index, picked in self.list.rows:
            track = tracks[track_id]
            text = Text.assemble(
                "» " if picked else "  ",
                fit(track.title, title_width),
                "  ",
                (fit(track.artist, width - title_width), "dim"),
                f"{format_time(track.duration):>8}",
                no_wrap=True,
            )
            options.append(Option(text))
        if more > 0:
            options.append(Option(Text(f"  and {count(more, 'more song')}", style="dim"), disabled=True))
        if not options:
            options.append(Option(Text("  Nothing plays after this.", style="dim"), disabled=True))
        highlighted = self.list.highlighted or 0
        self.list.clear_options()
        self.list.add_options(options)
        self.list.highlighted = min(highlighted, len(self.list.rows) - 1) if self.list.rows else None

    def _current(self) -> tuple[int, int, bool] | None:
        row = self.list.highlighted
        return self.list.rows[row] if row is not None and row < len(self.list.rows) else None

    def on_option_list_option_selected(self) -> None:
        if (row := self._current()) and self._is_current(row):
            self.app.play_from_queue(*row)
            self.list.highlighted = 0
        self.update()

    def _is_current(self, row: tuple[int, int, bool]) -> bool:
        """The queue may have moved on since it was drawn."""
        track_id, index, picked = row
        entries = self.app.queue.upcoming if picked else self.app.queue.following()
        return index < len(entries) and entries[index] == track_id

    def action_pick(self) -> None:
        if row := self._current():
            self.app.queue.play_next(row[0])
            self.app.main.reload()
            self.update()

    def action_move(self, delta: int) -> None:
        row = self._current()
        if row is None or not row[2] or not self._is_current(row):
            return
        picked, index = self.app.queue.upcoming, row[1]
        if 0 <= index + delta < len(picked):
            picked.insert(index + delta, picked.pop(index))
            self.list.highlighted = index + delta
            self.update()
