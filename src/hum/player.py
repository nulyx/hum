"""Audio playback through mpv. Knows nothing about the UI or the database."""

from __future__ import annotations

import contextlib
import math
import os
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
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


# mpv's own Lua scripts: overlays and menus for a video window, which hum does not have.
# Depending on the version, only some of them exist.
_SCRIPTS = (
    "osc load-scripts load-stats-overlay load-console load-osd-console load-auto-profiles load-select"
    " load-positioning load-commands load-context-menu"
).split()


@lru_cache(maxsize=1)
def _without_scripts() -> dict[str, str]:
    """The options that keep mpv from starting its scripts.

    They cost time and memory for nothing, and the Lua in them has crashed on Windows.
    """
    mpv = load_mpv()
    handle = mpv._mpv_create()
    options = {}
    for name in _SCRIPTS:
        with contextlib.suppress(AttributeError):  # this version does not have it
            mpv._mpv_set_option_string(handle, name.encode(), b"no")
            options[name.replace("-", "_")] = "no"
    mpv._mpv_terminate_destroy(handle)
    return options


class _Deck:
    """One mpv instance. The player has a second one only for crossfading."""

    def __init__(self, player: Player, number: int, options: dict) -> None:
        mpv = load_mpv()
        self._player = player
        self._number = number
        self.position = 0.0
        self.duration: float | None = None
        self.entry: int | None = None  # the loaded file, or None
        self.gain = 0.0
        self.level = 1.0  # 0 to 1, changes while crossfading
        options = {**_without_scripts(), **options}
        self._mpv = mpv.MPV(vid="no", ytdl=False, volume_max=200, audio_client_name="hum", **options)
        self.apply_volume()
        self._mpv.observe_property("time-pos", self._position_changed)
        self._mpv.observe_property("duration", self._duration_changed)
        end_file = mpv.MpvEventEndFile

        @self._mpv.event_callback("end-file")
        def ended(event) -> None:
            data = event.data
            if data.reason == end_file.EOF:
                player._ended(self, self._unique(data.playlist_entry_id), None)
            elif data.reason == end_file.ERROR:
                if data.error == _AO_INIT_FAILED:
                    message = AUDIO_DEVICE_ERROR
                else:
                    message = "The file could not be played (broken or unsupported format)."
                player._ended(self, self._unique(data.playlist_entry_id), message)

    def _unique(self, mpv_id: int) -> int:
        """Both decks count their entries from 1; this keeps them apart."""
        return mpv_id * 2 + self._number

    def _position_changed(self, _name: str, value: float | None) -> None:
        self.position = value or 0.0
        self._player._moved(self)

    def _duration_changed(self, _name: str, value: float | None) -> None:
        self.duration = value

    def load(self, source: Path | str, gain: float, start: float, append: bool = False) -> int:
        # The gain is a filter of this file only, so it changes exactly where one song meets the next.
        audio_filter = f"@gain:lavfi=[volume={gain:.2f}dB]"
        options = f"af=%{len(audio_filter)}%{audio_filter}"
        if start:
            options += f",start={start:.2f}"
        arguments = ["append" if append else "replace"]
        if self._mpv.mpv_version_tuple >= (0, 38, 0):
            arguments.append("-1")
        name = str(source) if os.name == "nt" else os.fsencode(source)
        return self._unique(self._mpv.command("loadfile", name, *arguments, options)["playlist_entry_id"])

    def play(self, source: Path | str, gain: float, start: float, paused: bool) -> None:
        self.position = start
        self.duration = None
        self.gain = gain
        self.pause(paused)
        self.entry = self.load(source, gain, start)

    def clear_next(self) -> None:
        self._mpv.command("playlist-clear")

    def is_playing(self, entry: int) -> bool:
        return any(item.get("current") and self._unique(item["id"]) == entry for item in self._mpv.playlist)

    def set_user_agent(self, value: str) -> None:
        self._mpv["user-agent"] = value

    def set_gain(self, gain: float) -> None:
        self.gain = gain
        if self.entry is not None:
            with contextlib.suppress(SystemError):  # the file is still being opened
                self._mpv.command("af-command", "gain", "volume", f"{gain:.2f}dB")

    def apply_volume(self) -> None:
        # mpv's volume is cubic: 60 * log10(volume / 100) dB
        self._mpv.volume = self._player.volume * self.level ** (1 / 3)

    def pause(self, paused: bool) -> None:
        self._mpv.pause = paused

    def seek(self, seconds: float) -> None:
        with contextlib.suppress(SystemError):  # the file is still being opened
            self._mpv.command("seek", seconds, "relative")

    def stop(self) -> None:
        self.entry = None
        self._mpv.command("stop")
        self.position = 0.0
        self.duration = None

    def close(self) -> None:
        self._mpv.terminate()


@dataclass(frozen=True)
class _Next:
    """The song that is ready to follow the current one."""

    source: str
    gain: float
    fade: float  # seconds of crossfade; 0: gapless
    entry: int | None  # already in mpv's own list; None when crossfading


class Player:
    """on_end(entry, error) is called on mpv's thread when a track ends by itself.

    entry is the number returned by play(); it tells a late "ended" event of an
    earlier track apart. error is None if the track ended normally.

    prepare() names the song that comes next. If play() is then called with that song
    when the current one has ended, it follows without a gap. With a crossfade the
    current song counts as ended a few seconds early and fades out by itself.
    """

    def __init__(self, on_end: Callable[[int, str | None], None], volume: int = 80, **options) -> None:
        self._on_end = on_end
        self._options = options
        self._volume = volume
        self.paused = False
        self._next: _Next | None = None
        self._finished = False  # on_end was called for the current entry
        self._fade: _Fade | None = None
        self._deck = _Deck(self, 0, options)
        self._other: _Deck | None = None

    # --- called on mpv's threads ---

    def _ended(self, deck: _Deck, entry: int, error: str | None) -> None:
        if deck is self._deck and entry == deck.entry and not self._finished:
            self._finished = True
            self._on_end(entry, error)

    def _moved(self, deck: _Deck) -> None:
        coming = self._next
        entry, duration = deck.entry, deck.duration  # read once: the UI thread may stop the deck meanwhile
        if coming is None or not coming.fade or self._finished or deck is not self._deck:
            return
        if entry is not None and duration and deck.position > 0 and duration - deck.position <= coming.fade:
            self._finished = True
            self._on_end(entry, None)

    # --- state ---

    @property
    def entry(self) -> int | None:
        """The loaded file, or None."""
        return self._deck.entry

    @property
    def position(self) -> float:
        return self._deck.position

    @property
    def duration(self) -> float | None:
        return self._deck.duration

    @property
    def volume(self) -> int:
        return self._volume

    @volume.setter
    def volume(self, value: int) -> None:
        self._volume = max(0, min(100, value))
        for deck in self._decks():
            deck.apply_volume()

    @property
    def gain(self) -> float:
        return self._deck.gain

    @gain.setter
    def gain(self, value: float) -> None:
        self._deck.set_gain(value)

    def _decks(self) -> list[_Deck]:
        return [deck for deck in (self._deck, self._other) if deck]

    # --- playback ---

    def play(
        self,
        source: Path | str,
        gain: float = 0.0,
        start: float = 0.0,
        paused: bool = False,
        headers: dict[str, str] | None = None,
    ) -> int:
        """Play a file or an address, from start seconds on. gain is in dB."""
        coming, self._next = self._next, None
        follows = coming and self._finished and coming.source == str(source) and not start and not paused
        if follows and coming.fade:
            self._cross(coming)
        elif follows and self._deck.is_playing(coming.entry):
            # mpv has gone on by itself
            self._deck.entry = coming.entry
            self._deck.gain = coming.gain
        else:
            self.end_fade()
            if headers:
                self._deck.set_user_agent(headers.get("User-Agent", ""))
            self.paused = paused
            self._deck.play(source, gain, start, paused)
        self._finished = False
        return self._deck.entry

    def prepare(self, source: Path | str | None, gain: float = 0.0, fade: float = 0.0) -> None:
        """Name the song that comes next, or None if that is not known. Can be called again and again."""
        if self._finished or self._deck.entry is None:
            return  # too late: the end of the current song is being handled
        old = self._next
        if source is None:
            if old is None:
                return
        elif old and (old.source, old.gain, old.fade) == (str(source), gain, fade):
            return
        self._next = None
        if old and old.entry is not None:
            self._deck.clear_next()
        if source is not None:
            entry = None if fade else self._deck.load(source, gain, 0.0, append=True)
            self._next = _Next(str(source), gain, fade, entry)

    def _cross(self, coming: _Next) -> None:
        self.end_fade()
        old = self._deck
        seconds = min(coming.fade, (old.duration or 0.0) - old.position)
        new = self._other or _Deck(self, 1, self._options)
        self._deck, self._other = new, old
        new.level = 0.0
        new.apply_volume()
        new.play(coming.source, coming.gain, 0.0, self.paused)
        self._fade = _Fade(self, old, new, max(0.1, seconds))
        self._fade.start()

    def end_fade(self) -> None:
        """Silence the song that is fading out, if there is one."""
        fade, self._fade = self._fade, None
        if fade:
            fade.finish()

    def release(self) -> None:
        """Close every file except the one that is playing."""
        self.end_fade()
        self.prepare(None)

    def stop(self) -> None:
        self._next = None
        self._finished = False
        self.end_fade()
        self._deck.stop()

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        for deck in self._decks():
            deck.pause(self.paused)

    def seek(self, seconds: float) -> None:
        if self.entry is not None:
            self._deck.seek(seconds)

    def close(self) -> None:
        self.end_fade()
        for deck in self._decks():
            deck.close()


class _Fade(threading.Thread):
    """Turns one deck down and the other one up."""

    STEP = 0.03

    def __init__(self, player: Player, old: _Deck, new: _Deck, seconds: float) -> None:
        super().__init__(daemon=True)
        self._player, self._old, self._new = player, old, new
        self._seconds = seconds
        self._stop_now = threading.Event()

    def run(self) -> None:
        elapsed, before = 0.0, time.monotonic()
        while elapsed < self._seconds and not self._stop_now.wait(self.STEP):
            now = time.monotonic()
            # the new song may still be opening, and nothing moves while paused
            if not self._player.paused and self._new.position > 0:
                elapsed += now - before
                angle = min(1.0, elapsed / self._seconds) * math.pi / 2
                self._set(math.cos(angle), math.sin(angle))  # keeps the sum equally loud
            before = now
        self._set(0.0, 1.0)
        self._old.stop()

    def _set(self, old: float, new: float) -> None:
        for deck, level in ((self._old, old), (self._new, new)):
            deck.level = max(0.0, level)
            deck.apply_volume()

    def finish(self) -> None:
        self._stop_now.set()
        self.join()
