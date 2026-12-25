"""Media keys and desktop media controls on Linux, through the MPRIS D-Bus interface.

Desktops such as KDE and GNOME forward media keys to MPRIS players and show the
current track in their media applet and on the lock screen.
"""

# ruff: noqa: F722, F821, N802  (D-Bus type signatures as annotations, D-Bus member names)

import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from dbus_fast import NameFlag, PropertyAccess, RequestNameReply, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, dbus_method, dbus_property, dbus_signal

NAME = "org.mpris.MediaPlayer2.hum"
PATH = "/org/mpris/MediaPlayer2"
_LOOP = {"off": "None", "all": "Playlist", "one": "Track"}
_REPEAT = {loop: repeat for repeat, loop in _LOOP.items()}


@dataclass(frozen=True)
class State:
    status: str = "Stopped"  # Playing, Paused or Stopped
    track_id: int | None = None
    title: str = ""
    artist: str = ""
    duration: float | None = None
    volume: int = 100
    shuffle: bool = False
    repeat: str = "off"
    art: str = ""  # address of the picture


class _Root(ServiceInterface):
    def __init__(self, command: Callable[..., None]) -> None:
        super().__init__("org.mpris.MediaPlayer2")
        self._command = command

    @dbus_method()
    def Raise(self) -> None:
        pass  # a terminal program cannot bring its window to the front

    @dbus_method()
    def Quit(self) -> None:
        self._command("quit")

    @dbus_property(access=PropertyAccess.READ)
    def CanQuit(self) -> "b":
        return True

    @dbus_property(access=PropertyAccess.READ)
    def CanRaise(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def HasTrackList(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def Identity(self) -> "s":
        return "hum"

    @dbus_property(access=PropertyAccess.READ)
    def SupportedUriSchemes(self) -> "as":
        return []

    @dbus_property(access=PropertyAccess.READ)
    def SupportedMimeTypes(self) -> "as":
        return []


class _Player(ServiceInterface):
    def __init__(self, command: Callable[..., None], position: Callable[[], float]) -> None:
        super().__init__("org.mpris.MediaPlayer2.Player")
        self._command = command
        self._position = position
        self.state = State()

    def update(self, state: State) -> None:
        old, self.state = self.state, state
        changed: dict[str, Any] = {}
        if state.status != old.status:
            changed["PlaybackStatus"] = state.status
        if self._metadata(state) != self._metadata(old):
            changed["Metadata"] = self._metadata(state)
        if (state.track_id is None) != (old.track_id is None):
            changed |= dict.fromkeys(("CanGoNext", "CanGoPrevious", "CanSeek"), state.track_id is not None)
        if state.volume != old.volume:
            changed["Volume"] = state.volume / 100
        if state.shuffle != old.shuffle:
            changed["Shuffle"] = state.shuffle
        if state.repeat != old.repeat:
            changed["LoopStatus"] = _LOOP[state.repeat]
        if changed:
            self.emit_properties_changed(changed)

    @staticmethod
    def _metadata(state: State) -> dict[str, Variant]:
        if state.track_id is None:
            return {"mpris:trackid": Variant("o", "/org/mpris/MediaPlayer2/TrackList/NoTrack")}
        metadata = {
            "mpris:trackid": Variant("o", f"/hum/track/{state.track_id}"),
            "xesam:title": Variant("s", state.title),
        }
        if state.artist:
            metadata["xesam:artist"] = Variant("as", [state.artist])
        if state.duration:
            metadata["mpris:length"] = Variant("x", int(state.duration * 1_000_000))
        if state.art:
            metadata["mpris:artUrl"] = Variant("s", state.art)
        return metadata

    @dbus_method()
    def Next(self) -> None:
        self._command("next")

    @dbus_method()
    def Previous(self) -> None:
        self._command("previous")

    @dbus_method()
    def Pause(self) -> None:
        self._command("pause")

    @dbus_method()
    def PlayPause(self) -> None:
        self._command("toggle_pause")

    @dbus_method()
    def Stop(self) -> None:
        self._command("pause")

    @dbus_method()
    def Play(self) -> None:
        self._command("play")

    @dbus_method()
    def Seek(self, offset: "x") -> None:
        self._command("seek", offset / 1_000_000)

    @dbus_method()
    def SetPosition(self, track: "o", position: "x") -> None:
        if track == f"/hum/track/{self.state.track_id}":  # otherwise meant for an earlier track
            self._command("seek", position / 1_000_000 - self._position())

    @dbus_method()
    def OpenUri(self, uri: "s") -> None:
        pass

    @dbus_signal()
    def Seeked(self, position: float) -> "x":
        return int(position * 1_000_000)

    @dbus_property(access=PropertyAccess.READ)
    def PlaybackStatus(self) -> "s":
        return self.state.status

    @dbus_property()
    def LoopStatus(self) -> "s":
        return _LOOP[self.state.repeat]

    @LoopStatus.setter
    def LoopStatus(self, value: "s") -> None:
        if value in _REPEAT:
            self._command("repeat", _REPEAT[value])

    @dbus_property()
    def Shuffle(self) -> "b":
        return self.state.shuffle

    @Shuffle.setter
    def Shuffle(self, value: "b") -> None:
        self._command("shuffle", value)

    @dbus_property()
    def Volume(self) -> "d":
        return self.state.volume / 100

    @Volume.setter
    def Volume(self, value: "d") -> None:
        self._command("volume", round(value * 100))

    @dbus_property()
    def Rate(self) -> "d":
        return 1.0

    @Rate.setter
    def Rate(self, value: "d") -> None:
        pass

    @dbus_property(access=PropertyAccess.READ)
    def Metadata(self) -> "a{sv}":
        return self._metadata(self.state)

    @dbus_property(access=PropertyAccess.READ)
    def Position(self) -> "x":
        return int(self._position() * 1_000_000)

    @dbus_property(access=PropertyAccess.READ)
    def MinimumRate(self) -> "d":
        return 1.0

    @dbus_property(access=PropertyAccess.READ)
    def MaximumRate(self) -> "d":
        return 1.0

    @dbus_property(access=PropertyAccess.READ)
    def CanGoNext(self) -> "b":
        return self.state.track_id is not None

    @dbus_property(access=PropertyAccess.READ)
    def CanGoPrevious(self) -> "b":
        return self.state.track_id is not None

    @dbus_property(access=PropertyAccess.READ)
    def CanPlay(self) -> "b":
        return True

    @dbus_property(access=PropertyAccess.READ)
    def CanPause(self) -> "b":
        return True

    @dbus_property(access=PropertyAccess.READ)
    def CanSeek(self) -> "b":
        return self.state.track_id is not None

    @dbus_property(access=PropertyAccess.READ)
    def CanControl(self) -> "b":
        return True


class MediaControls:
    """command(name, *arguments) is called when the desktop asks for something; position() is in seconds."""

    def __init__(self, bus: MessageBus, player: _Player) -> None:
        self._bus = bus
        self._player = player

    @classmethod
    async def connect(cls, command: Callable[..., None], position: Callable[[], float]) -> "MediaControls":
        """Raises an exception if there is no session bus."""
        bus = await MessageBus().connect()
        player = _Player(command, position)
        bus.export(PATH, _Root(command))
        bus.export(PATH, player)
        reply = await bus.request_name(NAME, NameFlag.DO_NOT_QUEUE)
        if reply is not RequestNameReply.PRIMARY_OWNER:  # another hum is running
            await bus.request_name(f"{NAME}.instance{os.getpid()}")
        return cls(bus, player)

    def update(self, state: State) -> None:
        if self._bus.connected:
            self._player.update(state)

    def seeked(self, position: float) -> None:
        if self._bus.connected:
            self._player.Seeked(position)

    def close(self) -> None:
        self._bus.disconnect()
