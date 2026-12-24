"""Play queue: next/previous, shuffle and repeat logic."""

from __future__ import annotations

import random
from collections.abc import Iterable

REPEAT_MODES = ("off", "all", "one")


class PlayQueue:
    """A queue of track ids.

    The position of the current track is remembered even if it is removed from
    the playlist, so "next" continues from the same place.
    """

    def __init__(self) -> None:
        self.current: int | None = None
        self.shuffle = False
        self.repeat = "off"
        self._source: list[int] = []
        self._order: list[int] = []
        self._next = 0  # index in _order of the item to play after current

    def __len__(self) -> int:
        return len(self._order)

    def start(self, items: Iterable[int], current: int) -> None:
        self._source = list(items)
        self.current = current
        self._rebuild()

    def _rebuild(self) -> None:
        self._order = list(self._source)
        if self.shuffle:
            random.shuffle(self._order)
            if self.current in self._order:
                self._order.remove(self.current)
                self._order.insert(0, self.current)
        self._locate()

    def _locate(self) -> None:
        if self.current in self._order:
            self._next = self._order.index(self.current) + 1

    def sync(self, items: Iterable[int]) -> None:
        """Update the queue after its playlist changed (tracks added, removed or sorted)."""
        items = list(items)
        if items == self._source:
            return
        keep = set(items)
        played = [i for i in self._order[: self._next] if i in keep]
        if self.shuffle:
            upcoming = [i for i in self._order[self._next :] if i in keep]
            for item in keep.difference(self._order):
                upcoming.insert(random.randint(0, len(upcoming)), item)
            self._order = played + upcoming
        else:
            self._order = items
        self._source = items
        self._next = len(played)
        self._locate()

    def toggle_shuffle(self) -> bool:
        self.shuffle = not self.shuffle
        self._rebuild()
        return self.shuffle

    def cycle_repeat(self) -> str:
        self.repeat = REPEAT_MODES[(REPEAT_MODES.index(self.repeat) + 1) % len(REPEAT_MODES)]
        return self.repeat

    def next(self, finished: bool = False) -> int | None:
        """The next track, or None at the end. finished: the track ended by itself."""
        if finished and self.repeat == "one" and self.current in self._order:
            return self.current
        if self._next >= len(self._order):
            if self.repeat == "off" or not self._order:
                return None
            if self.shuffle:
                random.shuffle(self._order)
                # do not start the new round with the track that just played
                if len(self._order) > 1 and self._order[0] == self.current:
                    self._order.append(self._order.pop(0))
            self._next = 0
        self.current = self._order[self._next]
        self._next += 1
        return self.current

    def previous(self) -> int | None:
        """The previous track, or None at the start (unless repeating)."""
        position = self._next - 1 if self.current in self._order else self._next
        if position <= 0:
            if self.repeat == "off" or not self._order:
                return None
            position = len(self._order)
        self.current = self._order[position - 1]
        self._next = position
        return self.current
