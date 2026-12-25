"""Play queue: next/previous, shuffle, repeat and tracks picked to play next."""

from __future__ import annotations

import random
from collections.abc import Iterable

REPEAT_MODES = ("off", "all", "one")


class PlayQueue:
    """A queue of track ids.

    Tracks normally play in the order of their playlist. The position is remembered
    even if the current track is removed from the playlist, or while a track picked
    with play_next() is playing, so the queue continues from the same place.
    """

    def __init__(self) -> None:
        self.current: int | None = None
        self.shuffle = False
        self.repeat = "off"
        self.upcoming: list[int] = []  # picked by the user, played before the rest
        self._source: list[int] = []
        self._order: list[int] = []
        self._anchor: int | None = None  # the last track played from _order
        self._next = 0  # index in _order of the item to play after the anchor
        self._round: list[int] | None = None  # when shuffling: the order after this one, once it is known

    def __len__(self) -> int:
        return len(self.upcoming) + len(self._order)

    def start(self, items: Iterable[int], current: int) -> None:
        self._source = list(items)
        self.current = self._anchor = current
        self._rebuild()

    def _rebuild(self) -> None:
        self._round = None
        self._order = list(self._source)
        if self.shuffle:
            random.shuffle(self._order)
            if self._anchor in self._order:
                self._order.remove(self._anchor)
                self._order.insert(0, self._anchor)
        self._locate()

    def _locate(self) -> None:
        if self._anchor in self._order:
            self._next = self._order.index(self._anchor) + 1

    def sync(self, items: Iterable[int]) -> None:
        """Update the queue after its playlist changed (tracks added, removed or sorted)."""
        items = list(items)
        if items == self._source:
            return
        self._round = None
        keep = set(items)
        played = [i for i in self._order[: self._next] if i in keep]
        if self.shuffle:
            rest = [i for i in self._order[self._next :] if i in keep]
            for item in keep.difference(self._order):
                rest.insert(random.randint(0, len(rest)), item)
            self._order = played + rest
        else:
            self._order = items
        self._source = items
        self._next = len(played)
        self._locate()

    def set_shuffle(self, shuffle: bool) -> None:
        if shuffle != self.shuffle:
            self.shuffle = shuffle
            self._rebuild()

    def cycle_repeat(self) -> str:
        self.repeat = REPEAT_MODES[(REPEAT_MODES.index(self.repeat) + 1) % len(REPEAT_MODES)]
        return self.repeat

    def play_next(self, item: int) -> bool:
        """Play the track after the current one, or take that back. Returns whether it is lined up."""
        if item in self.upcoming:
            self.upcoming.remove(item)
            return False
        self.upcoming.append(item)
        return True

    def _next_round(self) -> list[int]:
        """The order that follows the current one when everything is repeated."""
        if not self.shuffle:
            return self._order
        if self._round is None:
            self._round = random.sample(self._order, len(self._order))
        # do not start the new round with the track that just played
        if len(self._round) > 1 and self._round[0] == self.current:
            self._round.append(self._round.pop(0))
        return self._round

    def peek(self, finished: bool = False) -> int | None:
        """What next() would return, without moving on."""
        if self.upcoming:
            return self.upcoming[0]
        picked = self.current != self._anchor
        if finished and self.repeat == "one" and (picked or self.current in self._order):
            return self.current
        if self._next < len(self._order):
            return self._order[self._next]
        if self.repeat == "off" or not self._order:
            return None
        return self._next_round()[0]

    def next(self, finished: bool = False) -> int | None:
        """The next track, or None at the end. finished: the track ended by itself."""
        item = self.peek(finished)
        if item is None:
            return None
        if self.upcoming:
            self.upcoming.pop(0)
        elif finished and self.repeat == "one" and item == self.current:
            pass
        else:
            if self._next >= len(self._order):
                self._order, self._round = self._next_round(), None
                self._next = 0
            self._anchor = item
            self._next += 1
        self.current = item
        return item

    def following(self) -> list[int]:
        """What plays after the picked tracks, in order."""
        rest = self._order[self._next :]
        if self.repeat == "off" or not self._order:
            return rest
        return rest + (self._next_round() if self.shuffle else self._order[: self._next])

    def jump(self, index: int, picked: bool) -> None:
        """Continue from an entry of upcoming (picked) or of following()."""
        if picked:
            self.current = self.upcoming.pop(index)
            return
        for _ in range(index + 1):
            if self._next >= len(self._order):
                self._order, self._round = self._next_round(), None
                self._next = 0
            self.current = self._anchor = self._order[self._next]
            self._next += 1

    def previous(self) -> int | None:
        """The previous track, or None at the start (unless repeating)."""
        picked = self.current != self._anchor
        position = self._next if picked or self._anchor not in self._order else self._next - 1
        if position <= 0:
            if self.repeat == "off" or not self._order:
                return None
            position = len(self._order)
        self.current = self._anchor = self._order[position - 1]
        self._next = position
        return self.current
