"""Parts of the main screen: playlists, song table and the now playing bar.

Song names are always passed as Text/Content; in a plain str Textual would take
square brackets such as "[Live]" for markup and swallow them.
"""

from __future__ import annotations

from collections.abc import Iterable

from rich.cells import cell_len, set_cell_size
from rich.console import Group
from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.widget import Widget
from textual.widgets import DataTable, Input, OptionList
from textual.widgets.option_list import Option

from ..db import ERROR, READY, Playlist, Track


def format_time(seconds: float | None) -> str:
    if seconds is None:
        return "-:--"
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{secs:02}" if hours else f"{minutes}:{secs:02}"


def count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def fit(text: str, width: int) -> str:
    """Make the text exactly this wide, cutting it with … if it is too long."""
    if cell_len(text) <= width:
        return set_cell_size(text, width)
    return set_cell_size(text, max(0, width - 1)) + "…"


def color(widget: Widget, name: str) -> str:
    """A color of the current theme, such as "primary"."""
    return widget.app.theme_variables[name]


def key_hints(widget: Widget, pairs: Iterable[tuple[str, str]]) -> Text:
    accent = color(widget, "primary")
    return Text("   ").join(Text.assemble((key, accent), " ", (label, "dim")) for key, label in pairs)


class Sidebar(OptionList):
    """Left side: All songs, the playlists, + new playlist."""

    ALL = "all"
    NEW = "new"

    def show(self, total: int, playlists: Iterable[Playlist], selected: int | None) -> None:
        options = [Option(self._row("All songs", total), id=self.ALL)]
        options += [Option(self._row(p.name, p.count, " ↻" if p.youtube_id else ""), id=str(p.id)) for p in playlists]
        options.append(Option(Text("+ new playlist", style="dim"), id=self.NEW))
        with self.prevent(OptionList.OptionHighlighted):
            self.clear_options()
            self.add_options(options)
            self.highlighted = self.get_option_index(self.ALL if selected is None else str(selected))

    def _row(self, name: str, total: int, mark: str = "") -> Text:
        width = (self.scrollable_content_region.width or 24) - 2  # padding of an option
        number = str(total)
        room = width - len(number) - 1
        if cell_len(name + mark) > room:
            name = fit(name, room - cell_len(mark))
        return Text.assemble(fit(name + mark, room), " ", (number, "dim"), no_wrap=True)


class SongTable(DataTable[Text]):
    """Right side: the songs of the selected playlist."""

    _FIXED = {"mark": 1, "duration": 7, "download": 10}

    def __init__(self, **kwargs) -> None:
        super().__init__(cursor_type="row", **kwargs)
        self._shown: dict[int, tuple[Text, ...]] = {}
        self._tracks: list[Track] = []
        self._playing: int | None = None
        self._progress: dict[int, str] = {}
        self._upcoming: list[int] = []
        self._built_width = 0

    @property
    def track_id(self) -> int | None:
        """The track under the cursor."""
        if 0 <= self.cursor_row < len(self._tracks):
            return self._tracks[self.cursor_row].id
        return None

    def show(
        self, tracks: list[Track], playing: int | None, progress: dict[int, str], upcoming: Iterable[int] = ()
    ) -> None:
        same_rows = [t.id for t in tracks] == [t.id for t in self._tracks]
        cursor_id, cursor_row = self.track_id, self.cursor_row
        self._tracks, self._playing, self._progress = tracks, playing, progress
        self._upcoming = list(upcoming)
        if same_rows and self._built_width:
            self._update_cells(tracks)
        else:
            self._rebuild(cursor_id, cursor_row)

    def update_progress(self, progress: dict[int, str]) -> None:
        changed = {track_id for track_id, _ in self._progress.items() ^ progress.items()}
        if changed:
            self._progress = progress
            self._update_cells([track for track in self._tracks if track.id in changed])

    def select_track(self, track_id: int) -> None:
        for row, track in enumerate(self._tracks):
            if track.id == track_id:
                self.move_cursor(row=row)

    def _on_resize(self, event: events.Resize) -> None:
        super()._on_resize(event)
        if self.scrollable_content_region.width != self._built_width:
            self._rebuild(self.track_id, self.cursor_row)

    def _rebuild(self, cursor_id: int | None, cursor_row: int) -> None:
        width = self.scrollable_content_region.width
        if not width:
            return  # not laid out yet; the first Resize builds it
        self._built_width = width
        scroll_y = self.scroll_y
        self.clear(columns=True)
        flexible = max(20, width - sum(self._FIXED.values()) - 2 * self.cell_padding * 5)
        title_width = flexible * 3 // 5
        self.add_column("", width=self._FIXED["mark"], key="mark")
        self.add_column("Title", width=title_width, key="title")
        self.add_column("Artist", width=flexible - title_width, key="artist")
        self.add_column(Text("Length", justify="right"), width=self._FIXED["duration"], key="duration")
        self.add_column(Text("Download", justify="right"), width=self._FIXED["download"], key="download")
        self._shown = {track.id: self._cells(track) for track in self._tracks}
        for track in self._tracks:
            self.add_row(*self._shown[track.id], key=str(track.id))
        ids = [track.id for track in self._tracks]
        row = ids.index(cursor_id) if cursor_id in ids else min(cursor_row, len(ids) - 1)
        if ids:
            self.scroll_to(y=scroll_y, animate=False, immediate=True)
            self.move_cursor(row=max(0, row))

    def _update_cells(self, tracks: list[Track]) -> None:
        if not self._built_width:
            return
        for track in tracks:
            cells = self._cells(track)
            for column, old, new in zip(self.ordered_columns, self._shown[track.id], cells, strict=True):
                if old != new or old.style != new.style:
                    self.update_cell(str(track.id), column.key, new)
            self._shown[track.id] = cells

    def _cells(self, track: Track) -> tuple[Text, ...]:
        playing = track.id == self._playing
        style = f"bold {color(self, 'primary')}" if playing else "" if track.status == READY else "dim"
        if track.status == ERROR:
            download = Text("failed", style=color(self, "error"), justify="right")
        else:
            download = Text(self._progress.get(track.id, ""), style=color(self, "success"), justify="right")

        def cell(text: str, **options) -> Text:
            return Text(text, style=style, no_wrap=True, overflow="ellipsis", **options)

        return (
            cell("▶" if playing else "»" if track.id in self._upcoming else ""),
            cell(track.title),
            cell(track.artist),
            cell(format_time(track.duration), justify="right"),
            download,
        )


class FindBox(Input):
    """Filters the open list while typing."""

    BINDINGS = [Binding("down,enter", "to_songs"), Binding("escape", "screen.clear_find")]

    def action_to_songs(self) -> None:
        self.screen.query_one(SongTable).focus()


class NowPlaying(Widget):
    """Bottom: current track, progress bar, volume, shuffle and repeat state."""

    REPEAT = {"off": "off", "all": "all", "one": "one song"}

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._state: tuple = (None, False, 0, None, 80, False, "off", "")

    def show(
        self,
        track: Track | None,
        paused: bool,
        position: float,
        duration: float | None,
        volume: int,
        shuffle: bool,
        repeat: str,
        sleep: str,
    ) -> None:
        state = (track, paused, position, duration, volume, shuffle, repeat, sleep)
        if state != self._state:
            self._state = state
            self.refresh()

    def render(self) -> Group:
        track, paused, position, duration, volume, shuffle, repeat, sleep = self._state
        accent = color(self, "primary")
        width = self.content_size.width
        modes = [
            ("+-", f"volume {volume}"),
            ("s", f"shuffle: {'on' if shuffle else 'off'}"),
            ("r", f"repeat: {self.REPEAT[repeat]}"),
        ]
        modes = key_hints(self, [("z", f"sleep: {sleep}"), *modes] if sleep else modes)
        room = max(0, width - len(modes) - 2)
        if track is None:
            top = Text(fit("Nothing playing", room), style="dim")
        else:
            icon = "Ⅱ " if paused else "▶ "
            top = Text(fit(f"{icon}{track.title}" + (f"  {track.artist}" if track.artist else ""), room))
            top.stylize(f"bold {accent}", 0, len(icon) + len(track.title))
        top.append("  ").append(modes)

        elapsed, total = format_time(position if track else None), format_time(duration if track else None)
        bar_width = max(0, width - len(elapsed) - len(total) - 2)
        filled = int(bar_width * min(1.0, position / duration)) if track and duration else 0
        bar = Text.assemble(elapsed, " ", ("━" * filled, accent), ("─" * (bar_width - filled), "dim"), " ", total)
        return Group(top, bar)


class Shortcuts(Widget):
    """The line of shortcuts at the bottom. Drops what does not fit; ? and q always stay."""

    MAIN = [
        ("/", "add"),
        ("f", "find"),
        ("space", "pause"),
        ("n p", "next/previous"),
        ("x", "play next"),
        ("a", "add to playlist"),
        ("e", "edit"),
        ("d", "remove"),
        ("o", "sort"),
        ("← →", "seek"),
        (",", "settings"),
    ]
    ALWAYS = [("?", "help"), ("q", "quit")]

    def render(self) -> Text:
        for count in range(len(self.MAIN), -1, -1):
            line = key_hints(self, self.MAIN[:count] + self.ALWAYS)
            if line.cell_len <= self.content_size.width:
                break
        return line
