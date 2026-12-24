"""Çalma sırası: sonraki/önceki, karıştırma ve tekrar mantığı."""

from __future__ import annotations

import random
from collections.abc import Iterable

REPEAT_MODES = ("off", "all", "one")


class PlayQueue:
    """Şarkı kimliklerinden oluşan sıra.

    Çalınan şarkı listeden çıkarılsa bile yeri hatırlanır, böylece "sonraki"
    kaldığı yerden devam eder.
    """

    def __init__(self) -> None:
        self.current: int | None = None
        self.shuffle = False
        self.repeat = "off"
        self._source: list[int] = []
        self._order: list[int] = []
        self._next = 0  # current'tan sonra çalınacak öğenin _order içindeki yeri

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
        """Çalınan liste değişince (ekleme, çıkarma, sıralama) sırayı günceller."""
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
        """Sonraki şarkı; sıra bittiyse None. finished: şarkı kendiliğinden bitti."""
        if finished and self.repeat == "one" and self.current in self._order:
            return self.current
        if self._next >= len(self._order):
            if self.repeat == "off" or not self._order:
                return None
            if self.shuffle:
                random.shuffle(self._order)
                # yeni tur az önce çalan şarkıyla başlamasın
                if len(self._order) > 1 and self._order[0] == self.current:
                    self._order.append(self._order.pop(0))
            self._next = 0
        self.current = self._order[self._next]
        self._next += 1
        return self.current

    def previous(self) -> int | None:
        """Önceki şarkı; baştaysa (ve tekrar kapalıysa) None."""
        position = self._next - 1 if self.current in self._order else self._next
        if position <= 0:
            if self.repeat == "off" or not self._order:
                return None
            position = len(self._order)
        self.current = self._order[position - 1]
        self._next = position
        return self.current
