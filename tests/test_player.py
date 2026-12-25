"""The player with the real mpv library, but without a sound card."""

import math
import os
import struct
import sys
import threading
import time
import wave
from array import array

import pytest

from hum.player import Player, load_mpv

try:
    load_mpv()
except (OSError, AttributeError):
    pytest.skip("needs libmpv", allow_module_level=True)

RATE = 44100


def tone(path, seconds, first=0, frequency=441, amplitude=8000):
    """A sine tone; first is the number of the first sample, to continue an earlier file."""
    count = int(seconds * RATE)
    samples = array(
        "h", (int(amplitude * math.sin(2 * math.pi * frequency * (first + n) / RATE)) for n in range(count))
    )
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(samples.tobytes())
    return count


def recorded(path):
    """The samples that mpv has written with ao=pcm."""
    data = path.read_bytes()
    channels = struct.unpack("<H", data[22:24])[0]
    samples = array("f")
    start = data.index(b"data") + 8
    samples.frombytes(data[start : start + (len(data) - start) // 4 * 4])
    return samples[::channels]


class Listener:
    def __init__(self, **options):
        self.ends = []
        self.event = threading.Event()
        self.player = Player(self.ended, volume=100, **options)

    def ended(self, entry, error):
        self.ends.append((entry, error))
        self.event.set()

    def wait(self, seconds=8):
        assert self.event.wait(seconds), "the song did not end"
        self.event.clear()
        return self.ends[-1]


def until(condition, seconds=8):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


@pytest.fixture
def listen():
    made = []

    def make(**options):
        made.append(Listener(**options))
        return made[-1]

    yield make
    for listener in made:
        listener.player.close()


def test_prepared_song_follows_without_a_gap(listen, tmp_path):
    a, b, out = tmp_path / "a.wav", tmp_path / "b.wav", tmp_path / "out.wav"
    length = tone(a, 1.2)
    length += tone(b, 0.8, first=length)
    listener = listen(ao="pcm", ao_pcm_file=str(out))
    player = listener.player
    first = player.play(a, paused=True)
    player.prepare(b)
    player.prepare(b)  # asking again changes nothing
    player.toggle_pause()
    assert listener.wait() == (first, None)
    second = player.play(b)
    assert second != first
    assert listener.wait() == (second, None)
    player.close()
    listener.player.close = lambda: None

    samples = recorded(out)
    assert len(samples) == length  # nothing is missing and nothing was added
    steps = [abs(y - x) for x, y in zip(samples, samples[1:], strict=False)]
    assert max(steps) < 0.02  # the wave goes on smoothly


def test_each_song_has_its_own_gain(listen, tmp_path):
    a, b, out = tmp_path / "a.wav", tmp_path / "b.wav", tmp_path / "out.wav"
    length = tone(a, 0.5)
    tone(b, 0.5, first=length)
    listener = listen(ao="pcm", ao_pcm_file=str(out))
    player = listener.player
    player.play(a, paused=True)
    player.prepare(b, gain=-6.0)
    player.toggle_pause()
    listener.wait()
    player.play(b, gain=-6.0)
    assert player.gain == -6.0
    listener.wait()
    player.close()
    listener.player.close = lambda: None
    samples = recorded(out)
    before, after = max(samples[length - 2000 : length]), max(samples[length : length + 2000])
    assert after / before == pytest.approx(0.5, abs=0.01)


def test_another_song_than_the_prepared_one(listen, tmp_path):
    for name in "abc":
        tone(tmp_path / f"{name}.wav", 0.6 if name == "a" else 30)
    listener = listen(ao="null")
    player = listener.player
    player.play(tmp_path / "a.wav")
    player.prepare(tmp_path / "b.wav")
    listener.wait()
    player.play(tmp_path / "c.wav")
    until(lambda: player.position > 0.1)
    assert player._deck._mpv.path.endswith("c.wav")
    player.prepare(tmp_path / "b.wav")
    player.play(tmp_path / "a.wav")  # the user picks a song before the end
    until(lambda: player._deck._mpv.path.endswith("a.wav"))
    listener.wait()
    until(lambda: player._deck._mpv.idle_active)  # the prepared song was forgotten


def test_nothing_follows_after_taking_it_back(listen, tmp_path):
    tone(tmp_path / "a.wav", 0.6)
    tone(tmp_path / "b.wav", 30)
    listener = listen(ao="null")
    player = listener.player
    player.play(tmp_path / "a.wav")
    player.prepare(tmp_path / "b.wav")
    player.prepare(None)
    listener.wait()
    until(lambda: player._deck._mpv.idle_active)


def test_crossfade(listen, tmp_path):
    tone(tmp_path / "a.wav", 2.5)
    tone(tmp_path / "b.wav", 30)
    listener = listen(ao="null")
    player = listener.player
    first = player.play(tmp_path / "a.wav")
    player.prepare(tmp_path / "b.wav", fade=1.0)
    started = time.monotonic()
    assert listener.wait() == (first, None)
    assert time.monotonic() - started < 2.4  # before the end
    second = player.play(tmp_path / "b.wav")
    old, new = player._other, player._deck
    assert second != first and old.entry == first
    until(lambda: 0.2 < new.level < 0.95)
    assert old.level**2 + new.level**2 == pytest.approx(1, abs=0.1)
    assert old.position > 1 and new.position < 1  # both are playing

    player.toggle_pause()
    time.sleep(0.1)
    level = new.level
    time.sleep(0.2)
    assert new.level == level and old._mpv.pause and new._mpv.pause
    player.toggle_pause()

    until(lambda: new.level == 1.0 and old.entry is None)
    assert listener.ends == [(first, None)]  # the end of the faded song is not reported again
    assert player.entry == second


def test_choosing_a_song_ends_the_crossfade(listen, tmp_path):
    for name in "abc":
        tone(tmp_path / f"{name}.wav", 1.6 if name == "a" else 30)
    listener = listen(ao="null")
    player = listener.player
    player.play(tmp_path / "a.wav")
    player.prepare(tmp_path / "b.wav", fade=1.0)
    listener.wait()
    player.play(tmp_path / "b.wav")
    old = player._other
    until(lambda: player._deck.level > 0.1)
    entry = player.play(tmp_path / "c.wav")
    assert old.entry is None and player._deck.level == 1.0
    until(lambda: player.position > 0.1)
    assert player.entry == entry and player._deck._mpv.path.endswith("c.wav")


def test_broken_file_is_reported(listen, tmp_path):
    (tmp_path / "broken.mp3").write_bytes(b"nothing")
    listener = listen(ao="null")
    entry = listener.player.play(tmp_path / "broken.mp3")
    assert listener.wait()[0] == entry
    assert "could not be played" in listener.ends[-1][1]


def test_gain_can_change_while_playing(listen, tmp_path):
    tone(tmp_path / "a.wav", 30)
    player = listen(ao="null").player
    player.play(tmp_path / "a.wav", gain=-3.0, start=5.0)
    until(lambda: player.position > 5.1)
    player.gain = -12.0
    assert player.gain == -12.0
    until(lambda: player.position > 5.3)


def test_names_with_special_characters(listen, tmp_path):
    path = tmp_path / "a, b=c %4% [d] ü.wav"
    tone(path, 0.3)
    listener = listen(ao="null")
    entry = listener.player.play(path)
    assert listener.wait() == (entry, None)


async def test_the_app_plays_a_playlist_without_gaps(db, tmp_path):
    """Everything together: the queue, the app and mpv."""
    from test_ui import fake_scanner

    from hum.ui.app import HumApp

    length = 0
    for name in "abc":
        path = tmp_path / f"{name}.wav"
        length += tone(path, 1.0, first=length)
        db.add_track(name, path=path)
    made = []

    def player(on_end, volume):
        made.append(Player(on_end, volume, ao="null"))
        return made[-1]

    app = HumApp(db, player_factory=player, scanner_factory=fake_scanner)
    moved_on = []
    async with app.run_test() as pilot:
        await pilot.pause()
        original = made[0]._deck.is_playing

        def is_playing(entry):
            moved_on.append(original(entry))
            return moved_on[-1]

        made[0]._deck.is_playing = is_playing
        await pilot.press("enter")
        for _ in range(600):
            await pilot.pause(0.01)
            if app.playing is None:
                break
    app.downloader.stop()
    app.scanner.stop()
    made[0].close()
    assert app.playing is None
    assert moved_on == [True, True]  # mpv had gone on by itself both times


@pytest.mark.skipif(sys.platform != "linux", reason="reads the names of the threads from /proc")
def test_mpv_starts_no_scripts(listen):
    listen(ao="null")
    time.sleep(0.2)
    names = []
    for thread in os.listdir("/proc/self/task"):
        with open(f"/proc/self/task/{thread}/comm") as file:
            names.append(file.read())
    assert not [name for name in names if name.startswith("lua")]
