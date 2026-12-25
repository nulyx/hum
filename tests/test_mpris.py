"""Talks to the MPRIS interface over a private D-Bus daemon."""

import shutil
import subprocess
from dataclasses import replace

import pytest
from dbus_fast import Variant
from dbus_fast.aio import MessageBus

from hum.mpris import NAME, PATH, MediaControls, State

pytestmark = pytest.mark.skipif(not shutil.which("dbus-daemon"), reason="needs a D-Bus daemon")


@pytest.fixture
def private_bus(monkeypatch):
    daemon = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address"], stdout=subprocess.PIPE)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", daemon.stdout.readline().decode().strip())
    yield
    daemon.terminate()
    daemon.wait()


async def client(name=NAME):
    bus = await MessageBus().connect()
    proxy = bus.get_proxy_object(name, PATH, await bus.introspect(name, PATH))
    return (
        bus,
        proxy.get_interface("org.mpris.MediaPlayer2.Player"),
        proxy.get_interface("org.freedesktop.DBus.Properties"),
    )


async def test_commands_reach_the_player(private_bus):
    calls = []
    controls = await MediaControls.connect(lambda *call: calls.append(call), lambda: 10.0)
    controls.update(State("Playing", 7, "Title", "Artist", 200, 50))
    bus, player, _ = await client()
    await player.call_play_pause()
    await player.call_next()
    await player.call_seek(5_000_000)
    await player.call_set_position("/hum/track/7", 60_000_000)
    await player.call_set_position("/hum/track/3", 60_000_000)  # an earlier track
    await player.set_volume(0.3)
    await player.set_loop_status("Track")
    await player.set_shuffle(True)
    assert calls == [
        ("toggle_pause",), ("next",), ("seek", 5.0), ("seek", 50.0),
        ("volume", 30), ("repeat", "one"), ("shuffle", True),
    ]  # fmt: skip
    bus.disconnect()
    controls.close()


async def test_state_is_published(private_bus):
    controls = await MediaControls.connect(lambda *call: None, lambda: 12.5)
    bus, player, properties = await client()
    changes = []
    properties.on_properties_changed(lambda interface, changed, invalidated: changes.append(changed))
    assert await player.get_playback_status() == "Stopped"

    state = State("Playing", 7, "Title", "Artist", 200, 50)
    controls.update(state)
    controls.update(state)  # nothing new, no signal
    assert await player.get_playback_status() == "Playing"
    metadata = await player.get_metadata()
    assert metadata["xesam:title"] == Variant("s", "Title")
    assert metadata["xesam:artist"] == Variant("as", ["Artist"])
    assert metadata["mpris:length"] == Variant("x", 200_000_000)
    assert "mpris:artUrl" not in metadata  # it is loaded later
    assert await player.get_position() == 12_500_000
    assert await player.get_volume() == 0.5
    assert len(changes) == 1
    assert changes[0]["PlaybackStatus"] == Variant("s", "Playing")
    controls.update(replace(state, art="file:///tmp/a.jpg"))
    assert (await player.get_metadata())["mpris:artUrl"] == Variant("s", "file:///tmp/a.jpg")
    assert len(changes) == 2 and list(changes[1]) == ["Metadata"]
    bus.disconnect()
    controls.close()


async def test_second_instance_gets_its_own_name(private_bus):
    first = await MediaControls.connect(lambda *call: None, lambda: 0.0)
    second = await MediaControls.connect(lambda *call: None, lambda: 0.0)
    bus = await MessageBus().connect()
    proxy = bus.get_proxy_object(
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        await bus.introspect("org.freedesktop.DBus", "/org/freedesktop/DBus"),
    )
    names = await proxy.get_interface("org.freedesktop.DBus").call_list_names()
    assert sum(name.startswith(NAME) for name in names) == 2
    for connection in (bus, first, second):
        getattr(connection, "disconnect", getattr(connection, "close", None))()
