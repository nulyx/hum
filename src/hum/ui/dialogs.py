"""Dialogs. All of them return None when cancelled with Esc."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.content import Content
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Input, Label, OptionList, SelectionList, Static
from textual.widgets.option_list import Option
from textual.widgets.selection_list import Selection

from .. import library, youtube
from ..links import Kind, parse
from ..paths import display_path
from ..player import AUDIO_DEVICE_ERROR
from ..youtube import Video
from .jobs import run_in_background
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


HELP = [
    ("Songs", [
        ("/", "add songs: link, search, file or folder"),
        ("f", "find in this list, Esc shows all again"),
        ("Enter", "play (on a failed download: retry)"),
        ("x", "play next, again to take it back"),
        ("a", "add to another playlist"),
        ("e", "edit title and artist"),
        ("d", "remove from this playlist (keeps the file)"),
        ("D", "delete from the library or from disk"),
        ("t", "retry a failed download"),
        ("o", "sort"),
        ("Shift+↑ ↓", "move up/down in the playlist"),
    ]),
    ("Playback", [
        ("Space", "pause / resume"),
        ("n  p", "next / previous"),
        ("← →", "seek 5 seconds"),
        ("+ -", "volume"),
        ("s", "shuffle"),
        ("r", "repeat: off, all, one song"),
        ("z", "sleep timer"),
    ]),
    ("Search results", [
        ("Space", "select"),
        ("p", "listen without downloading, again to stop"),
        ("← →", "seek 10 seconds while listening"),
    ]),
    ("Playlists (left side)", [
        ("Tab", "switch between playlists and songs"),
        ("e", "rename, or follow a YouTube playlist"),
        ("u", "get new songs of a followed playlist (↻)"),
        ("d", "delete the playlist (keeps the songs)"),
        ("Shift+↑ ↓", "move the playlist"),
    ]),
    ("General", [
        (",", "settings: format, folder, loudness, theme"),
        ("?", "this help"),
        ("q", "quit"),
    ]),
]  # fmt: skip


@dataclass(frozen=True)
class Target:
    """Where added songs go."""

    playlist_id: int | None  # None: library only
    folder: Path


class ResultList(SelectionList[Video]):
    NEAR = 6  # rows before the end at which more results are needed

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

    class NearEnd(Message):
        """The last results are coming into view."""

    class Listen(Message):
        def __init__(self, video: Video) -> None:
            super().__init__()
            self.video = video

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

    def action_new_search(self) -> None:
        self.screen.query_one(Input).focus()


class AddDialog(Dialog):
    """The "/" dialog: a single box for a link, a search or a file path."""

    BINDINGS = [Binding("ctrl+t", "change_target", priority=True)]
    RESULT_HINT = "p listen · Enter download · / search · Esc close"
    PAGE = 20  # results loaded at a time
    INPUT_HINT = "Enter search or add · Ctrl+T target · Esc close"

    app: HumApp

    def __init__(self, target: Target) -> None:
        super().__init__()
        self.target = target
        self._job = 0
        self._results: Iterator[Video] | None = None  # where more results come from; None: there are no more
        self._loading_more = False
        self._listener: Player | None = None  # separate from the main player, which only pauses
        self._listening: Video | None = None
        self._interrupted = False  # the main player was playing and has to go on afterwards

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog wide"):
            yield Label("Add songs", classes="title")
            yield Input(placeholder="YouTube link, song name, or path of a file or folder")
            yield Label("", id="target", markup=False)
            yield Label("", id="status", markup=False)
            yield ResultList()
            yield Label(self.INPUT_HINT, id="hint", classes="hint")

    def on_mount(self) -> None:
        self.query_one(ResultList).display = False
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

    def _show_target(self) -> None:
        playlist_id = self.target.playlist_id
        name = "All songs" if playlist_id is None else self.app.db.playlist(playlist_id).name
        self.query_one("#target", Label).update(
            f"Target (Ctrl+T): {name}  ·  Folder: {display_path(self.target.folder)}"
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
            self._background(
                "Reading the playlist…",
                lambda: youtube.fetch_playlist(query.value),
                lambda result: self._confirm_playlist(query.value, result),
            )
        elif query.kind is Kind.PATH:
            self._add_path(Path(query.value).expanduser())
        elif query.kind is Kind.SEARCH:
            self._background("Searching…", lambda: self._search(query.value), self._show_results)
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

    # --- search results ---

    def _search(self, text: str) -> tuple[Iterator[Video], list[Video]]:
        results = iter(youtube.search(text))
        return results, list(islice(results, self.PAGE))

    def _hide_results(self) -> None:
        self._results = None
        self._loading_more = False
        self.query_one(ResultList).display = False
        self.query_one("#hint", Label).update(self.INPUT_HINT)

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

    def on_result_list_near_end(self) -> None:
        results = self._results
        if results is None or self._loading_more:
            return
        self._loading_more = True
        if not self._listening:
            self._say("Loading more results…")

        def done(videos: list[Video] | None, error: Exception | None) -> None:
            if self._results is not results or self not in self.app.screen_stack:
                return  # another search has started or the dialog is closed
            self._loading_more = False
            if not self._listening:
                self._say(youtube.explain(error) if error else "", error=error is not None)
            if videos:
                self._add_results(videos)
            if not videos or len(videos) < self.PAGE:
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
        self._background(
            f"Loading “{event.video.title}”…", lambda: youtube.stream(event.video.id), self._start_listening
        )

    def _start_listening(self, stream: tuple[str, dict[str, str]]) -> None:
        if self._listener is None:
            self._listener = self.app.new_player(self._listening_ended)
        address, headers = stream
        self._listener.volume = self.app.player.volume
        self._listener.play(address, headers=headers)
        self._show_listening()

    def _show_listening(self) -> None:
        if self._listener and self._listener.entry is not None and self._listening:
            time = f"{format_time(self._listener.position)} / {format_time(self._listening.duration)}"
            status = self.query_one("#status", Label)
            self._say(fit(f"▶ {time}  {self._listening.title}", status.size.width or 60).rstrip())

    def _listening_ended(self, entry: int, error: str | None) -> None:
        if self._listener and entry == self._listener.entry:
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
                text.append(f"  {key:<11}").append(f"{description}\n")
        text.rstrip()
        with VerticalScroll(classes="dialog"):
            yield Static(text)
