"""Dialogs. All of them return None when cancelled with Esc."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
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
from ..youtube import Video
from .widgets import Sidebar, count, fit, format_time

if TYPE_CHECKING:
    from .app import HumApp


class Dialog(ModalScreen):
    BINDINGS = [("escape", "cancel", "Cancel")]

    def action_cancel(self) -> None:
        self.dismiss(None)


class ChoiceDialog(Dialog):
    """Lets the user pick one of several choices; also used for confirmations."""

    def __init__(self, title: str, choices: Sequence[tuple[str, Any]], message: str = "", start: int = 0) -> None:
        super().__init__()
        self._start = start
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
        ("Enter", "play (on a failed download: retry)"),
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
    ]),
    ("Playlists (left side)", [
        ("Tab", "switch between playlists and songs"),
        ("e", "rename"),
        ("d", "delete the playlist (keeps the songs)"),
        ("Shift+↑ ↓", "move the playlist"),
    ]),
    ("General", [
        (",", "settings"),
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
    BINDINGS = [Binding("enter", "submit"), Binding("slash", "new_search")]

    class Submitted(Message):
        def __init__(self, videos: list[Video]) -> None:
            super().__init__()
            self.videos = videos

    def action_submit(self) -> None:
        videos = self.selected
        if not videos and self.highlighted is not None:
            option = self.get_option_at_index(self.highlighted)
            videos = [] if option.disabled else [option.value]
        if videos:
            self.post_message(self.Submitted(videos))

    def action_new_search(self) -> None:
        self.screen.query_one(Input).focus()


class AddDialog(Dialog):
    """The "/" dialog: a single box for a link, a search or a file path."""

    BINDINGS = [Binding("ctrl+t", "change_target", priority=True)]
    RESULT_HINT = "Enter download · / search · Ctrl+T target · Esc close"
    INPUT_HINT = "Enter search or add · Ctrl+T change target · Esc close"

    app: HumApp

    class Finished(Message):
        """A background job has finished."""

        def __init__(self, job: int, then: Callable[[Any], None], result: Any, error: Exception | None) -> None:
            super().__init__()
            self.job, self.then, self.result, self.error = job, then, result, error

    def __init__(self, target: Target) -> None:
        super().__init__()
        self.target = target
        self._job = 0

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

    # --- background jobs ---

    def _background(self, status: str, work: Callable[[], Any], then: Callable[[Any], None]) -> None:
        """Run work on its own thread; the result is dropped if another job starts meanwhile.

        The thread is a daemon, so quitting during a search does not wait for it.
        """
        self._job += 1
        job = self._job
        self._say(status)

        def run() -> None:
            result, error = None, None
            try:
                result = work()
            except Exception as caught:
                error = caught
            with contextlib.suppress(RuntimeError):  # the app has closed in the meantime
                self.post_message(self.Finished(job, then, result, error))

        threading.Thread(target=run, daemon=True).start()

    def on_add_dialog_finished(self, event: Finished) -> None:
        if event.job != self._job:
            return
        self._say("")
        if event.error is not None:
            self._say(youtube.explain(event.error), error=True)
        else:
            event.then(event.result)

    def _say(self, message: str, error: bool = False) -> None:
        status = self.query_one("#status", Label)
        status.update(message)
        status.set_class(error, "problem")

    # --- target ---

    def _show_target(self) -> None:
        playlist_id = self.target.playlist_id
        name = "All songs" if playlist_id is None else self.app.db.playlist(playlist_id).name
        self.query_one("#target", Label).update(f"Target: {name}  ·  Folder: {display_path(self.target.folder)}")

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
        self._say("")
        self._hide_results()
        if query.kind is Kind.VIDEO:
            self._download([Video(query.value)])
        elif query.kind is Kind.PLAYLIST:
            self._background(
                "Reading the playlist…", lambda: youtube.fetch_playlist(query.value), self._confirm_playlist
            )
        elif query.kind is Kind.PATH:
            self._add_path(Path(query.value).expanduser())
        elif query.kind is Kind.SEARCH:
            self._background("Searching…", lambda: youtube.search(query.value), self._show_results)
        elif query.kind is Kind.UNSUPPORTED:
            self._say(query.value, error=True)

    def _download(self, videos: list[Video]) -> None:
        self.app.download(videos, self.target)
        self.dismiss(None)

    def _confirm_playlist(self, result: tuple[str, list[Video]]) -> None:
        title, videos = result
        if not videos:
            self._say("There is nothing to download in this playlist.", error=True)
            return
        known = len(self.app.db.known_youtube_ids(video.id for video in videos))
        new = len(videos) - known
        message = f"The playlist has {count(len(videos), 'song')}"
        message += f", {known} already in your library." if known else "."
        self.app.push_screen(
            ChoiceDialog(
                f"“{title}”: {count(new, 'song')} to download" if new else f"“{title}”: nothing new",
                [(f"Download {count(new, 'song')}" if new else "Add to the target playlist", True), ("Cancel", False)],
                message,
            ),
            lambda confirmed: confirmed and self._download(videos),
        )

    # --- search results ---

    def _hide_results(self) -> None:
        self.query_one(ResultList).display = False
        self.query_one("#hint", Label).update(self.INPUT_HINT)

    def _show_results(self, videos: list[Video]) -> None:
        if not videos:
            self._say("No results.")
            return
        results = self.query_one(ResultList)
        results.clear_options()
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
            results.add_option(Selection(row, video, disabled=video.live))
        results.display = True
        results.highlighted = 0
        results.focus()
        if known:
            self._say("✓ already in your library")
        self._show_result_hint(0)

    def on_selection_list_selected_changed(self, event: SelectionList.SelectedChanged) -> None:
        self._show_result_hint(len(event.selection_list.selected))

    def _show_result_hint(self, selected: int) -> None:
        start = f"{selected} selected" if selected else "Space select"
        self.query_one("#hint", Label).update(f"{start} · {self.RESULT_HINT}")

    def on_result_list_submitted(self, event: ResultList.Submitted) -> None:
        self._download(event.videos)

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
            text.append("\n" if index else "").append(f"{section}\n", style="bold #e8b26a")
            for key, description in keys:
                text.append(f"  {key:<11}").append(f"{description}\n")
        text.rstrip()
        with VerticalScroll(classes="dialog"):
            yield Static(text)
