"""Audio playback through mpv. Knows nothing about the UI or the database."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path

from .paths import DATA_DIR

_AO_INIT_FAILED = -14  # MPV_ERROR_AO_INIT_FAILED
AUDIO_DEVICE_ERROR = "The audio device could not be opened."


def load_mpv():
    """Load python-mpv; raises OSError if libmpv cannot be found."""
    if sys.platform == "darwin":
        # Homebrew's folder is not on the search path of a non-Homebrew Python
        known = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "/usr/local/lib:/usr/lib")
        if "/opt/homebrew/lib" not in known:
            os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = f"/opt/homebrew/lib:{known}"
    elif os.name == "nt" and str(DATA_DIR) not in os.environ["PATH"]:
        # the user may put libmpv-2.dll here
        os.environ["PATH"] = f"{DATA_DIR}{os.pathsep}{os.environ['PATH']}"
    import mpv

    return mpv


class Player:
    """on_end(entry, error) is called on mpv's thread when a track ends by itself.

    entry is the number returned by play(); it tells a late "ended" event of an
    earlier track apart. error is None if the track ended normally.
    """

    def __init__(self, on_end: Callable[[int, str | None], None], volume: int = 80, **options) -> None:
        mpv = load_mpv()
        self._on_end = on_end
        self.position = 0.0
        self.duration: float | None = None
        self.paused = False
        self.entry: int | None = None  # the loaded file, or None
        self._volume = volume
        self._gain = 0.0
        self._mpv = mpv.MPV(vid="no", ytdl=False, volume=volume, volume_max=200, audio_client_name="hum", **options)
        self._mpv.observe_property("time-pos", self._position_changed)
        self._mpv.observe_property("duration", self._duration_changed)
        end_file = mpv.MpvEventEndFile

        @self._mpv.event_callback("end-file")
        def ended(event) -> None:
            data = event.data
            if data.reason == end_file.EOF:
                self._on_end(data.playlist_entry_id, None)
            elif data.reason == end_file.ERROR:
                if data.error == _AO_INIT_FAILED:
                    message = AUDIO_DEVICE_ERROR
                else:
                    message = "The file could not be played (broken or unsupported format)."
                self._on_end(data.playlist_entry_id, message)

    def _position_changed(self, _name: str, value: float | None) -> None:
        self.position = value or 0.0

    def _duration_changed(self, _name: str, value: float | None) -> None:
        self.duration = value

    def play(
        self,
        source: Path | str,
        gain: float = 0.0,
        start: float = 0.0,
        paused: bool = False,
        headers: dict[str, str] | None = None,
    ) -> int:
        """Play a file or an address, from start seconds on. gain (dB) is added to the volume."""
        self.position = start
        self.duration = None
        self.gain = gain
        self.paused = self._mpv.pause = paused
        if headers:
            self._mpv["user-agent"] = headers.get("User-Agent", "")
        arguments = ["replace"]
        if start:
            if self._mpv.mpv_version_tuple >= (0, 38, 0):
                arguments.append("-1")
            arguments.append(f"start={start:.2f}")
        name = str(source) if os.name == "nt" else os.fsencode(source)
        self.entry = self._mpv.command("loadfile", name, *arguments)["playlist_entry_id"]
        return self.entry

    def stop(self) -> None:
        self.entry = None
        self._mpv.command("stop")
        self.position = 0.0
        self.duration = None

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self._mpv.pause = self.paused

    def seek(self, seconds: float) -> None:
        if self.entry is None:
            return
        try:
            self._mpv.command("seek", seconds, "relative")
        except SystemError:
            pass  # the file is still being opened

    @property
    def volume(self) -> int:
        return self._volume

    @volume.setter
    def volume(self, value: int) -> None:
        self._volume = max(0, min(100, value))
        self._apply_volume()

    @property
    def gain(self) -> float:
        return self._gain

    @gain.setter
    def gain(self, value: float) -> None:
        self._gain = value
        self._apply_volume()

    def _apply_volume(self) -> None:
        # mpv's volume is cubic: 60 * log10(volume / 100) dB
        self._mpv.volume = self._volume * 10 ** (self._gain / 60)

    def close(self) -> None:
        self._mpv.terminate()
