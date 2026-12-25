"""The numbers behind the visualizer.

mpv does not hand out the sound it plays, so ffmpeg decodes the same file a second
time, only around the position that is being played.
"""

from __future__ import annotations

import cmath
import math
import subprocess
import sys
import threading
from array import array
from collections.abc import Sequence
from pathlib import Path

RATE = 22050  # samples per second, enough for the frequencies shown
SIZE = 2048  # samples per picture, about a tenth of a second
LOWEST, HIGHEST = 45.0, 10000.0  # Hz
FLOOR, TOP = -62.0, -14.0  # dB that count as nothing and as a full bar
TILT = 3.0  # dB per octave added above 1 kHz and taken below, as music has less energy in high notes
AHEAD = 6  # seconds decoded in advance
BEHIND = 1  # seconds kept

_HALF = SIZE // 2
_WINDOW = [0.5 - 0.5 * math.cos(2 * math.pi * n / SIZE) for n in range(SIZE)]
_TURNS = {n: [cmath.exp(-2j * math.pi * k / n) for k in range(n // 2)] for n in (2**p for p in range(1, 12))}


def fft(values: Sequence[complex]) -> list[complex]:
    """The Fourier transform; the number of values has to be a power of two up to SIZE."""
    n = len(values)
    if n == 1:
        return list(values)
    even, odd = fft(values[::2]), fft(values[1::2])
    turned = [turn * value for turn, value in zip(_TURNS[n], odd, strict=True)]
    return [a + b for a, b in zip(even, turned, strict=True)] + [a - b for a, b in zip(even, turned, strict=True)]


def _strengths(samples: Sequence[int]) -> list[float]:
    """The strength of each frequency from 0 to RATE / 2; 1 is a full-scale tone."""
    scaled = [sample * factor for sample, factor in zip(samples, _WINDOW, strict=True)]
    # real numbers: two halves fit into one transform of half the size
    mixed = fft([complex(a, b) for a, b in zip(scaled[::2], scaled[1::2], strict=True)])
    turns = _TURNS[SIZE]
    result = []
    for k in range(_HALF):
        a, b = mixed[k], mixed[-k].conjugate()
        result.append(abs((a + b) - 1j * turns[k] * (a - b)) / 2)
    scale = 4 / SIZE / 32768
    return [value * scale for value in result]


def bars(samples: Sequence[int], number: int) -> list[float]:
    """The heights, from 0 to 1, of this many bars from low to high notes."""
    if number < 1:
        return []
    strengths = _strengths(samples)
    step = (HIGHEST / LOWEST) ** (1 / number)
    result = []
    for index in range(number):
        low = LOWEST * step**index
        first = round(low * SIZE / RATE)
        last = max(first + 1, round(low * step * SIZE / RATE))
        strongest = max(strengths[first:last])
        level = 20 * math.log10(strongest) if strongest > 1e-6 else -120.0
        level += TILT * math.log2(low / 1000)
        result.append(max(0.0, min(1.0, (level - FLOOR) / (TOP - FLOOR))))
    return result


class Samples:
    """The sound of one file around the position that is asked for."""

    def __init__(self, path: Path | str) -> None:
        self._path = str(path)
        self._condition = threading.Condition()
        self._data = bytearray()  # 16 bits per sample
        self._first = 0  # number of the first sample in _data
        self._wanted = 0
        self._ended = False  # ffmpeg has delivered everything
        self._run = 0  # counts the starts of ffmpeg, so that an old thread notices
        self._process: subprocess.Popen | None = None

    def at(self, position: float) -> array | None:
        """SIZE samples from position (in seconds) on, or None if they are not decoded yet."""
        start = max(0, int(position * RATE))
        with self._condition:
            end = self._first + len(self._data) // 2
            never = self._process is None and not self._ended
            if never or start < self._first or (start > end + RATE and not self._ended):
                self._restart(start)
                return None
            self._wanted = start
            drop = start - BEHIND * RATE - self._first
            if drop > RATE:
                del self._data[: drop * 2]
                self._first += drop
            self._condition.notify_all()
            offset = (start - self._first) * 2
            chunk = bytes(self._data[offset : offset + SIZE * 2])
        if len(chunk) < SIZE * 2:
            return None
        samples = array("h", chunk)
        if sys.byteorder == "big":
            samples.byteswap()
        return samples

    def _restart(self, start: int) -> None:
        self._kill()
        self._run += 1
        self._data.clear()
        self._first = self._wanted = start
        self._ended = False
        command = ["ffmpeg", "-nostdin", "-v", "quiet", "-ss", f"{start / RATE:.3f}", "-i", self._path]
        command += ["-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]
        try:
            self._process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            self._ended = True
            return
        threading.Thread(target=self._read, args=(self._process, self._run), daemon=True).start()

    def _read(self, process: subprocess.Popen, run: int) -> None:
        with process.stdout:
            while True:
                chunk = process.stdout.read(8192)
                with self._condition:
                    if run != self._run:
                        break
                    if not chunk:
                        self._ended = True
                        break
                    self._data += chunk
                    while run == self._run and self._first + len(self._data) // 2 > self._wanted + AHEAD * RATE:
                        self._condition.wait()
        process.wait()

    def _kill(self) -> None:
        if self._process:
            self._process.kill()

    def close(self) -> None:
        with self._condition:
            self._run += 1
            self._kill()
            self._condition.notify_all()
