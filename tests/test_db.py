import sqlite3
import threading

import pytest

from hum.db import _SCHEMA, ERROR, QUEUED, READY, Database, InvalidName


def titles(db, playlist_id=None):
    return [track.title for track in db.tracks(playlist_id)]


def test_track_round_trip(db):
    track_id = db.add_track("Kuzu Kuzu", "Tarkan", 234.5, "/m/kuzu.opus", "abcdefghijk")
    track = db.track(track_id)
    assert (track.title, track.artist, track.duration, track.path) == ("Kuzu Kuzu", "Tarkan", 234.5, "/m/kuzu.opus")
    assert track.status == READY
    assert track.label == "Tarkan - Kuzu Kuzu"
    assert db.track_by_path("/m/kuzu.opus") == track
    assert db.track_by_youtube_id("abcdefghijk") == track
    assert db.track(999) is None


def test_same_file_or_video_cannot_be_added_twice(db):
    db.add_track("A", path="/m/a.mp3", youtube_id="abcdefghijk")
    with pytest.raises(Exception, match="UNIQUE"):
        db.add_track("B", path="/m/a.mp3")
    with pytest.raises(Exception, match="UNIQUE"):
        db.add_track("B", youtube_id="abcdefghijk")


def test_known_youtube_ids(db):
    db.add_track("A", youtube_id="aaaaaaaaaaa")
    db.add_track("local", path="/m/a.mp3")
    assert db.known_youtube_ids(["aaaaaaaaaaa", "bbbbbbbbbbb"]) == {"aaaaaaaaaaa"}


def test_track_in_many_playlists_is_stored_once(db):
    rock, pop = db.create_playlist("Rock"), db.create_playlist("Pop")
    track_id = db.add_track("A", path="/m/a.mp3")
    assert db.add_to_playlist(rock, track_id)
    assert db.add_to_playlist(pop, track_id)
    assert not db.add_to_playlist(rock, track_id)
    assert len(db.tracks()) == 1
    assert db.playlists_with(track_id) == {rock, pop}

    db.remove_from_playlist(rock, track_id)
    assert titles(db, rock) == []
    assert titles(db, pop) == ["A"]
    assert titles(db) == ["A"]


def test_deleting_playlist_keeps_tracks(db):
    rock = db.create_playlist("Rock")
    db.add_to_playlist(rock, db.add_track("A"))
    db.delete_playlist(rock)
    assert db.playlists() == []
    assert titles(db) == ["A"]


def test_deleting_track_removes_it_from_playlists(db):
    rock = db.create_playlist("Rock")
    track_id = db.add_track("A")
    db.add_to_playlist(rock, track_id)
    db.delete_track(track_id)
    assert db.playlist(rock).count == 0


def test_playlist_names(db):
    rock = db.create_playlist("  Rock   Classics ")
    assert db.playlist(rock).name == "Rock Classics"
    with pytest.raises(InvalidName):
        db.create_playlist("rock classics")
    with pytest.raises(InvalidName):
        db.create_playlist("   ")
    db.rename_playlist(rock, "ROCK Classics")  # may change the case of its own name
    pop = db.create_playlist("Pop")
    with pytest.raises(InvalidName):
        db.rename_playlist(pop, "rock classics")
    assert [p.name for p in db.playlists()] == ["ROCK Classics", "Pop"]


def test_move_track_and_playlist(db):
    mix = db.create_playlist("Mix")
    ids = [db.add_track(name) for name in "ABC"]
    for track_id in ids:
        db.add_to_playlist(mix, track_id)
    assert db.move_track(mix, ids[2], -1)
    assert titles(db, mix) == ["A", "C", "B"]
    assert not db.move_track(mix, ids[0], -1)
    db.add_to_playlist(mix, db.add_track("D"))
    assert titles(db, mix) == ["A", "C", "B", "D"]

    other = db.create_playlist("Other")
    assert db.move_playlist(other, -1)
    assert [p.name for p in db.playlists()] == ["Other", "Mix"]


def test_sorting_ignores_case_and_accents(db):
    mix = db.create_playlist("Mix")
    for title, artist, duration in [("zil", "B", 10), ("Çiçek", "C", 30), ("cam", "A", 20), ("Dağ", "", None)]:
        db.add_to_playlist(mix, db.add_track(title, artist, duration))
    db.sort_playlist(mix, "title")
    assert titles(db, mix) == ["cam", "Çiçek", "Dağ", "zil"]
    db.sort_playlist(mix, "duration", reverse=True)
    assert titles(db, mix) == ["Çiçek", "cam", "zil", "Dağ"]
    assert titles(db) == ["zil", "Çiçek", "cam", "Dağ"]  # the library has its own order
    db.library_sort = ("artist", False)
    assert titles(db) == ["Dağ", "cam", "zil", "Çiçek"]


def test_download_states(db):
    track_id = db.add_track("?", youtube_id="aaaaaaaaaaa", status=QUEUED, folder="/m")
    assert [t.id for t in db.queued_tracks()] == [track_id]
    db.set_error(track_id, "The video is private.")
    assert (db.track(track_id).status, db.track(track_id).error) == (ERROR, "The video is private.")
    assert db.queued_tracks() == []
    db.set_queued(track_id)
    assert db.track(track_id).error is None
    db.set_metadata(track_id, "Title", "Artist", 12)
    db.set_ready(track_id, "/m/a.opus")
    track = db.track(track_id)
    assert (track.status, track.title, track.path, track.duration) == (READY, "Title", "/m/a.opus", 12)


def test_user_edit_survives_download_metadata(db):
    track_id = db.add_track("raw title", youtube_id="aaaaaaaaaaa", status=QUEUED)
    db.edit_track(track_id, "My name", "Me")
    db.set_metadata(track_id, "YouTube name", "Channel", 99)
    track = db.track(track_id)
    assert (track.title, track.artist, track.duration) == ("My name", "Me", 99)


def test_settings_survive_reopen(tmp_path):
    db = Database(tmp_path / "x" / "hum.db")
    assert db.get("volume", 80) == 80
    db.set("volume", 35)
    db.set("folder", "/music")
    db.close()
    db = Database(tmp_path / "x" / "hum.db")
    assert (db.get("volume"), db.get("folder")) == (35, "/music")
    db.close()


def test_failed_transaction_changes_nothing(db):
    with pytest.raises(RuntimeError):
        with db.transaction():
            db.create_playlist("Half")
            raise RuntimeError
    assert db.playlists() == []
    db.create_playlist("Whole")
    assert [p.name for p in db.playlists()] == ["Whole"]


def test_use_from_many_threads(db):
    mix = db.create_playlist("Mix")
    errors = []

    def add(start):
        try:
            for number in range(start, start + 25):
                with db.transaction():
                    db.add_to_playlist(mix, db.add_track(str(number)))
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=add, args=(n * 100,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert db.playlist(mix).count == 100


def test_database_of_the_first_release_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(_SCHEMA)  # the original schema, without the migrations
    old.execute("INSERT INTO tracks (title, artist, path, edited) VALUES ('Song', 'Artist', '/m/a.opus', 1)")
    old.execute("INSERT INTO playlists (name, position) VALUES ('Mix', 0)")
    old.execute("INSERT INTO playlist_tracks VALUES (1, 1, 0)")
    old.commit()
    old.close()
    for _ in range(2):  # opening it again must not fail either
        db = Database(path)
        (track,) = db.tracks(1)
        assert (track.title, track.path, track.gain, track.edited) == ("Song", "/m/a.opus", None, True)
        assert db.playlist(1).youtube_id is None
        db.close()


def test_gain_is_measured_again_for_a_new_file(db):
    track_id = db.add_track("A", path="/m/a.opus", youtube_id="aaaaaaaaaaa")
    assert [t.id for t in db.tracks_without_gain()] == [track_id]
    db.set_gain(track_id, -4.5)
    assert db.track(track_id).gain == -4.5
    assert db.tracks_without_gain() == []
    db.set_queued(track_id)
    db.set_ready(track_id, "/m/b.opus")
    assert db.track(track_id).gain is None


def test_followed_playlist(db):
    mix = db.create_playlist("Mix")
    db.follow(mix, "PL1")
    db.add_followed_videos(mix, ["a", "b", "a"])
    assert db.playlist(mix).youtube_id == "PL1"
    assert db.followed_videos(mix) == {"a", "b"}
    db.follow(mix, "PL1")  # no change, nothing is forgotten
    assert db.followed_videos(mix) == {"a", "b"}
    db.follow(mix, None)
    assert db.playlist(mix).youtube_id is None
    assert db.followed_videos(mix) == set()
