"""Evens out loudness: measures each track once and stores the volume change it needs.

The files themselves are never modified.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from .db import Database, Track

TARGET = -16.0  # LUFS
CEILING = -1.0  # dBFS; quiet tracks are not raised beyond this peak
MAX_SECONDS = 1200  # enough to judge very long recordings

_INTEGRATED = re.compile(r"^\s+I:\s+(-?[\d.]+) LUFS", re.MULTILINE)
_PEAK = re.compile(r"^\s+Peak:\s+(-?[\d.]+|-inf) dBFS", re.MULTILINE)


def gain_for(loudness: float, peak: float) -> float:
    if loudness <= -70:  # silence
        return 0.0
    return round(max(-24.0, min(TARGET - loudness, max(0.0, CEILING - peak), 12.0)), 1)


def measure(path: Path | str, started: Callable[[subprocess.Popen], None] = lambda process: None) -> float | None:
    """The gain in dB for a file, or None if it could not be measured."""
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-threads", "1", "-t", str(MAX_SECONDS), "-i", str(path)]
    # framelog=verbose hides the line per 100 ms and leaves only the summary
    command += ["-map", "0:a:0", "-af", "ebur128=peak=sample:framelog=verbose", "-f", "null", "-"]
    if shutil.which("nice"):
        command = ["nice", "-n", "15", *command]
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    started(process)
    output = process.communicate()[1].decode("utf-8", "replace")
    summary = output[output.rfind("Summary:") :]
    loudness, peak = _INTEGRATED.search(summary), _PEAK.search(summary)
    if process.returncode or not loudness or not peak:
        return None
    return gain_for(float(loudness[1]), float(peak[1]))


class LoudnessScanner:
    """Measures new tracks one by one on a background thread."""

    def __init__(self, db: Database, measure: Callable[..., float | None] = measure) -> None:
        self._db = db
        self._measure = measure
        self._wake = threading.Event()
        self._stopping = False
        self._process: subprocess.Popen | None = None
        self._failed: set[int] = set()
        self._thread = threading.Thread(target=self._work, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        """Look for tracks to measure; called when the library or the setting changes."""
        self._wake.set()

    def stop(self) -> None:
        self._stopping = True
        self._wake.set()
        if self._process:
            self._process.kill()
        if self._thread.is_alive():
            self._thread.join(2)

    def _work(self) -> None:
        while True:
            self._wake.clear()
            if self._stopping:
                return
            track = self._next()
            if track is None:
                self._wake.wait()
                continue
            gain = self._measure(track.path, self._started)
            self._process = None
            if self._stopping:
                return
            if gain is None:
                self._failed.add(track.id)
            else:
                self._db.set_gain(track.id, gain)

    def _next(self) -> Track | None:
        if not self._db.get("normalize", True):
            return None
        return next(
            (t for t in self._db.tracks_without_gain() if t.id not in self._failed and Path(t.path).exists()), None
        )

    def _started(self, process: subprocess.Popen) -> None:
        self._process = process
        if self._stopping:
            process.kill()
