import shutil
import subprocess
import time
from pathlib import Path

import pytest

from hum.loudness import LoudnessScanner, gain_for, measure


def test_gain():
    assert gain_for(-8.0, 0.0) == -8.0  # loud: turned down
    assert gain_for(-20.0, -10.0) == 4.0  # quiet with room to spare: turned up
    assert gain_for(-20.0, -3.0) == 2.0  # but never above the peak limit
    assert gain_for(-20.0, 0.0) == 0.0
    assert gain_for(-70.0, float("-inf")) == 0.0  # silence


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_measuring_real_files(tmp_path):
    def tone(name, volume):
        path = tmp_path / name
        source = f"sine=frequency=1000:duration=3,volume={volume}dB"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, path], check=True)
        return path

    loud, quiet = measure(tone("loud.flac", 15)), measure(tone("quiet.flac", -5))
    assert loud < quiet
    broken = tmp_path / "broken.mp3"
    broken.write_bytes(b"x" * 1000)
    assert measure(broken) is None


def test_scanner_measures_each_track_once(db, tmp_path):
    measured = []

    def fake(path, started):
        measured.append(path)
        return None if "broken" in path else -3.0

    for name in ("a.mp3", "broken.mp3", "b.mp3"):
        (tmp_path / name).write_bytes(b"x")
        db.add_track(name, path=tmp_path / name)
    db.add_track("missing", path=tmp_path / "missing.mp3")
    scanner = LoudnessScanner(db, fake)
    scanner.start()
    end = time.monotonic() + 5
    while len(measured) < 3 and time.monotonic() < end:
        time.sleep(0.005)
    scanner.wake()
    time.sleep(0.05)
    scanner.stop()
    assert [Path(path).name for path in measured] == ["b.mp3", "broken.mp3", "a.mp3"]
    assert {track.title: track.gain for track in db.tracks()} == {
        "a.mp3": -3.0, "b.mp3": -3.0, "broken.mp3": None, "missing": None,
    }  # fmt: skip


def test_scanner_rests_when_turned_off(db, tmp_path):
    db.set("normalize", False)
    (tmp_path / "a.mp3").write_bytes(b"x")
    db.add_track("a", path=tmp_path / "a.mp3")
    scanner = LoudnessScanner(db, lambda path, started: 1.0)
    scanner.start()
    time.sleep(0.05)
    assert db.tracks()[0].gain is None
    db.set("normalize", True)
    scanner.wake()
    time.sleep(0.05)
    scanner.stop()
    assert db.tracks()[0].gain == 1.0
