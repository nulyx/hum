"""UI tests. A fake player is used instead of playing sound."""

import itertools

import pytest

from hum.ui.app import HumApp
from hum.ui.widgets import Sidebar, fit, format_time


class FakePlayer:
    def __init__(self, on_end, volume):
        self.on_end = on_end
        self.volume = volume
        self.position, self.duration, self.paused, self.entry = 0.0, None, False, None
        self.played = []
        self._entries = itertools.count(1)

    def play(self, path):
        self.entry = next(self._entries)
        self.paused = False
        self.played.append(str(path))
        return self.entry

    def stop(self):
        self.entry = None

    def toggle_pause(self):
        self.paused = not self.paused

    def seek(self, seconds):
        self.position += seconds

    def finish(self, error=None):
        self.on_end(self.entry, error)

    def close(self):
        pass


@pytest.fixture
def app(db):
    return HumApp(db, player_factory=FakePlayer)


@pytest.fixture
def songs(db, tmp_path):
    """A, B and C in the playlist Mix; their files really exist."""
    mix = db.create_playlist("Mix")
    ids = []
    for name in "ABC":
        path = tmp_path / f"{name}.mp3"
        path.write_bytes(b"x")
        ids.append(db.add_track(name, "Artist", 100, path))
        db.add_to_playlist(mix, ids[-1])
    db.set("last_playlist", mix)
    return mix, ids


def names(db, playlist_id=None):
    return "".join(track.title for track in db.tracks(playlist_id))


async def test_last_playlist_and_volume_are_restored(app, db, songs):
    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.main.playlist_id == songs[0]
        await pilot.press("minus", "minus", "plus")
        assert app.player.volume == db.get("volume") == 75


async def test_play_next_previous_and_finish(app, songs):
    _, (a, b, c) = songs
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        assert app.playing_id == a
        await pilot.press("n")
        assert app.playing_id == b
        await pilot.press("p", "space")
        assert app.playing_id == a and app.player.paused
        old_entry = app.player.entry
        await pilot.press("n")
        app.player.on_end(old_entry, None)  # a late event of the old track does not skip a song
        await pilot.pause()
        assert app.playing_id == b
        app.player.finish()
        await pilot.pause()
        assert app.playing_id == c
        await pilot.press("n")  # n on the last song does not stop playback
        assert app.playing_id == c
        app.player.finish()
        await pilot.pause()
        assert app.playing_id is None


async def test_seek_keys(app, songs):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter", "right", "right", "left")
        assert app.player.position == 5


async def test_missing_file_is_skipped(app, songs, tmp_path):
    (tmp_path / "B.mp3").unlink()
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter", "n")
        assert app.playing.title == "C"


async def test_playback_stops_after_repeated_errors(app, db, songs):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("r", "enter")
        for _ in range(5):
            if app.player.entry:
                app.player.finish("broken")
            await pilot.pause()
        assert app.playing_id is None
        assert len(app.player.played) == 3


async def test_shortcuts_are_off_while_typing(app, db, songs):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("e", "end", *"qnd", "space", *"s?", "enter")
        await pilot.pause()
        assert db.tracks(songs[0])[0].title == "Aqnd s?"
        assert db.playlist(songs[0]).count == 3
        assert app.playing_id is None


async def test_edit_rejects_empty_title(app, db, songs):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("e", "backspace", "enter")
        await pilot.pause()
        assert app.screen is not app.main  # the dialog stayed open
        await pilot.press("escape")
        assert names(db, songs[0]) == "ABC"


async def test_remove_only_affects_the_playlist(app, db, songs, tmp_path):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("down", "d")
        assert names(db, songs[0]) == "AC"
        assert names(db) == "ABC"
        assert (tmp_path / "B.mp3").exists()


async def test_delete_asks_first(app, db, songs, tmp_path):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("D", "enter")  # default choice: Cancel
        await pilot.pause()
        assert names(db) == "ABC"
        await pilot.press("D", "down", "enter")  # from the library only
        await pilot.pause()
        assert names(db) == "BC"
        assert (tmp_path / "A.mp3").exists()
        await pilot.press("D", "down", "down", "enter")  # together with the file
        await pilot.pause()
        assert names(db) == "C"
        assert not (tmp_path / "B.mp3").exists()


async def test_move_and_sort(app, db, songs):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("shift+down", "shift+down")
        assert names(db, songs[0]) == "BCA"
        assert app.main.current_track().title == "A"
        await pilot.press("o", "enter")
        await pilot.pause()
        assert names(db, songs[0]) == "ABC"


async def test_playlist_lifecycle_from_sidebar(app, db, songs):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("shift+tab", "down", "enter")  # + new playlist
        await pilot.press(*"mix", "enter")
        await pilot.pause()
        assert len(db.playlists()) == 1  # no second list with the same name
        await pilot.press("2", "enter")
        await pilot.pause()
        assert [p.name for p in db.playlists()] == ["Mix", "mix2"]
        assert db.playlist(app.main.playlist_id).name == "mix2"

        app.main.query_one(Sidebar).focus()
        await pilot.press("e", "end", "x", "enter")
        await pilot.pause()
        assert db.playlist(app.main.playlist_id).name == "mix2x"
        await pilot.press("shift+up")
        assert [p.name for p in db.playlists()] == ["mix2x", "Mix"]
        await pilot.press("d", "down", "enter")
        await pilot.pause()
        assert [p.name for p in db.playlists()] == ["Mix"]
        assert app.main.playlist_id is None


async def test_add_to_another_playlist(app, db, songs):
    other = db.create_playlist("Other")
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("a", "down", "enter")
        await pilot.pause()
        assert names(db, other) == "A"
        assert len(db.tracks()) == 3


async def test_brackets_in_names_are_shown(app, db):
    db.create_playlist("Morning [chill]")
    db.add_track("Yellow [Live]", "Coldplay")
    async with app.run_test(size=(100, 24)) as pilot:
        await pilot.pause()
        svg = app.export_screenshot().replace("&#160;", " ")
        assert "Yellow [Live]" in svg
        assert "Morning [chill]" in svg


def test_formatting():
    assert format_time(None) == "-:--"
    assert format_time(65.9) == "1:05"
    assert format_time(3661) == "1:01:01"
    assert fit("abc", 5) == "abc  "
    assert fit("abcdef", 4) == "abc…"
