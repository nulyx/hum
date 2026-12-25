import subprocess

from hum.library import read_tags, update_tags


def test_update_tags_writes_the_latest_names(db, tmp_path):
    path = tmp_path / "a.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc", "-t", "0.1", str(path)], check=True)
    track_id = db.add_track("Old", "Artist", path=path)
    db.edit_track(track_id, "New", "Someone")
    assert update_tags(db, track_id)
    assert read_tags(path)[:2] == ("New", "Someone")


def test_update_tags_without_a_file(db, tmp_path):
    assert update_tags(db, db.add_track("A"))  # not downloaded yet: nothing to do
    assert update_tags(db, 99)  # deleted meanwhile
    assert not update_tags(db, db.add_track("B", path=tmp_path / "gone.mp3"))
