import base64
import subprocess
from io import BytesIO

import mutagen
import pytest
from mutagen.flac import Picture
from mutagen.id3 import APIC
from mutagen.mp4 import MP4Cover
from PIL import Image

from hum import covers, youtube


def picture(color="red", size=(20, 10)):
    data = BytesIO()
    Image.new("RGB", size, color).save(data, "PNG")
    return data.getvalue()


def audio(path):
    codec = ["-strict", "-2"] if path.suffix == ".opus" else []
    command = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc", "-t", "0.1", *codec, str(path)]
    subprocess.run(command, check=True)
    return mutagen.File(path)


def block(data, kind=3):
    result = Picture()
    result.data, result.type, result.mime = data, kind, "image/png"
    return result


@pytest.mark.parametrize("suffix", [".mp3", ".flac", ".m4a", ".opus", ".wav"])
def test_embedded(tmp_path, suffix):
    path = tmp_path / f"a{suffix}"
    file, data = audio(path), picture()
    assert covers.embedded(path) is None
    if file.tags is None:
        file.add_tags()
    if suffix in (".mp3", ".wav"):
        file.tags.add(APIC(encoding=3, mime="image/png", type=4, desc="back", data=b"back"))
        file.tags.add(APIC(encoding=3, mime="image/png", type=3, desc="front", data=data))
    elif suffix == ".flac":
        file.add_picture(block(b"back", 4))
        file.add_picture(block(data))
    elif suffix == ".m4a":
        file["covr"] = [MP4Cover(data, MP4Cover.FORMAT_PNG)]
    else:
        file["metadata_block_picture"] = [base64.b64encode(block(data).write()).decode()]
    file.save()
    assert covers.embedded(path) == data


def test_picture_in_the_folder(db, tmp_path):
    song = tmp_path / "a.mp3"
    song.write_bytes(b"x")
    track = db.track(db.add_track("A", path=song))
    assert covers.load(track) is None
    (tmp_path / "Folder.PNG").write_bytes(picture("blue"))
    image = covers.load(track)
    assert image.size == (20, 10) and image.getpixel((5, 5)) == (0, 0, 255)
    (tmp_path / "cover.jpg").write_bytes(b"broken")
    assert covers.load(track) is None


def test_thumbnail_comes_first_and_is_not_cropped(db, tmp_path, monkeypatch):
    song = tmp_path / "a.mp3"
    song.write_bytes(b"x")
    (tmp_path / "cover.png").write_bytes(picture("blue", (10, 10)))
    track = db.track(db.add_track("A", path=song, youtube_id="abc"))
    monkeypatch.setattr(covers, "from_youtube", lambda video_id: picture("red", (1280, 720)))
    image = covers.load(track)
    assert image.size == (640, 360) and image.getpixel((0, 0)) == (255, 0, 0)
    monkeypatch.setattr(covers, "from_youtube", lambda video_id: None)  # no connection
    assert covers.load(track).size == (10, 10)


def test_as_file(db, tmp_path, monkeypatch):
    folder, song = tmp_path / "covers", tmp_path / "a.mp3"
    file = audio(song)
    track = db.track(db.add_track("A", path=song))
    assert covers.as_file(track, folder) is None
    beside = tmp_path / "cover.png"
    beside.write_bytes(picture("blue"))
    assert covers.as_file(track, folder) == beside
    if file.tags is None:
        file.add_tags()
    file.tags.add(APIC(encoding=3, mime="image/png", type=3, desc="front", data=picture()))
    file.save()
    stored = covers.as_file(track, folder)
    assert stored.parent == folder and stored.suffix == ".png" and stored.read_bytes() == picture()
    assert covers.as_file(track, folder) == stored

    video = db.track(db.add_track("B", youtube_id="abc"))
    monkeypatch.setattr(youtube, "thumbnail", lambda video_id: b"thumbnail")
    assert covers.as_file(video, folder).read_bytes() == b"thumbnail"
    assert sorted(path.name for path in folder.iterdir()) == sorted([stored.name, "abc.jpg"])


def test_from_youtube_is_kept(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(youtube, "thumbnail", lambda video_id: calls.append(video_id) or b"data")
    assert covers.from_youtube("abc", tmp_path / "covers") == b"data"
    assert covers.from_youtube("abc", tmp_path / "covers") == b"data"
    assert calls == ["abc"]


def test_no_connection(tmp_path, monkeypatch):
    def fail(video_id):
        raise OSError("no connection")

    monkeypatch.setattr(youtube, "thumbnail", fail)
    assert covers.from_youtube("abc", tmp_path) is None
