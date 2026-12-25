import os

import pytest

from hum import m3u
from hum.m3u import Entry


def test_round_trip(db, tmp_path):
    inside, outside = tmp_path / "music" / "sub" / "ü [1].mp3", tmp_path / "other.mp3"
    inside.parent.mkdir(parents=True)
    for path in (inside, outside):
        path.write_bytes(b"x")
    db.add_track("One\nline", "Artist", 61.6, inside)
    db.add_track("Two", path=outside)
    db.add_track("Online", "A", 10, tmp_path / "gone.opus", youtube_id="a" * 11)
    db.add_track("Lost", path=tmp_path / "gone.mp3")
    file = tmp_path / "music" / "list.m3u8"
    assert m3u.write(file, "My list", db.tracks()) == 3
    text = file.read_text("utf-8")
    assert "#EXTINF:62,Artist - One line\n" + os.path.join("sub", "ü [1].mp3") in text  # relative
    assert str(outside) in text
    assert [path.name for path in file.parent.iterdir() if path.is_file()] == ["list.m3u8"]
    assert m3u.read(file) == (
        "My list",
        [
            Entry(path=inside, title="Artist - One line", duration=62),
            Entry(path=outside, title="Two"),
            Entry(youtube_id="a" * 11, title="A - Online", duration=10),
        ],
        0,
    )


def test_files_of_other_players(tmp_path):
    song = tmp_path / "sub" / "a b.mp3"
    song.parent.mkdir()
    song.write_bytes(b"x")
    file = tmp_path / "Old.m3u"
    lines = ["# comment", "sub\\a b.mp3", "", song.as_uri(), "http://radio.example/stream", "Çok.mp3"]
    file.write_bytes("\r\n".join(lines).encode("cp1252"))
    name, entries, skipped = m3u.read(file)
    assert (name, skipped) == ("Old", 1)
    assert [entry.path for entry in entries] == [song, song, tmp_path / "Çok.mp3"]


def test_file_name_that_looks_like_a_comment(db, tmp_path):
    song = tmp_path / "#1.mp3"
    song.write_bytes(b"x")
    db.add_track("One", path=song)
    m3u.write(tmp_path / "list.m3u8", "x", db.tracks())
    assert m3u.read(tmp_path / "list.m3u8")[1][0].path == song


def test_failed_export_keeps_the_old_file(db, tmp_path, monkeypatch):
    file = tmp_path / "list.m3u8"
    file.write_text("old")
    song = tmp_path / "a.mp3"
    song.write_bytes(b"x")
    db.add_track("One", path=song)

    def full(self, *args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("pathlib.Path.replace", full)
    with pytest.raises(OSError):
        m3u.write(file, "x", db.tracks())
    assert file.read_text() == "old" and len(list(tmp_path.glob("*.part"))) == 0
