"""UI tests. A fake player is used instead of playing sound."""

import itertools
import time

import pytest

from hum.db import ERROR
from hum.loudness import LoudnessScanner
from hum.ui.app import AFTER_SONG, HumApp
from hum.ui.dialogs import ChoiceDialog
from hum.ui.widgets import NowPlaying, Sidebar, fit, format_time


class FakePlayer:
    def __init__(self, on_end, volume):
        self.on_end = on_end
        self.volume = volume
        self.position, self.duration, self.paused, self.entry = 0.0, None, False, None
        self.gain = 0.0
        self.played = []
        self.prepared = None
        self._entries = itertools.count(1)

    def play(self, path, gain=0.0, start=0.0, paused=False, headers=None):
        self.entry = next(self._entries)
        self.gain, self.position, self.paused = gain, start, paused
        self.played.append(str(path))
        return self.entry

    def prepare(self, path, gain=0.0, fade=0.0):
        self.prepared = path and (str(path), gain, fade)

    def release(self):
        self.prepared = None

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


def fake_scanner(db):
    return LoudnessScanner(db, lambda path, started: None)


@pytest.fixture
def app(db):
    app = HumApp(db, player_factory=FakePlayer, scanner_factory=fake_scanner)
    yield app
    app.downloader.stop()
    app.scanner.stop()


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


async def settle(pilot, condition):
    """Wait for a background job to finish."""
    for _ in range(200):
        await pilot.pause(0.01)
        if condition():
            return
    raise AssertionError("timed out")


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


async def test_folder_that_is_gone_for_a_while(app, db, tmp_path, monkeypatch):
    """For example on a USB stick: one key must not mark the whole library as failed."""
    music = tmp_path / "stick"
    music.mkdir()
    for number in range(10):
        path = music / f"{number}.opus"
        path.write_bytes(b"x")
        db.add_track(str(number), "Artist", 100, path, youtube_id=f"video{number}")

    def failed():
        return [track.title for track in db.tracks() if track.status == ERROR]

    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        music.rename(tmp_path / "gone")
        await pilot.press("n")
        await pilot.pause()
        assert failed() == ["1", "2", "3"]
        app.recover()
        await settle(pilot, lambda: not app._recovering)
        assert failed() == ["1", "2", "3"]

        (tmp_path / "gone").rename(music)
        monkeypatch.setattr(app.downloader, "retry", None)
        app.retry([db.missing_tracks()[0].id])  # the file is there again, so nothing is downloaded
        assert failed() == ["2", "3"]
        monkeypatch.setattr("hum.ui.app.RECOVER_SECONDS", 0)
        await settle(pilot, lambda: not failed())
        assert len(app.queue) == 10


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
        await settle(pilot, lambda: len(app.main.tracks) == 1)
        assert names(db) == "C"
        assert not (tmp_path / "B.mp3").exists()


async def test_file_that_cannot_be_deleted_stays(app, db, songs, tmp_path):
    (tmp_path / "A.mp3").unlink()
    (tmp_path / "A.mp3").mkdir()  # unlink() fails for a folder
    async with app.run_test() as pilot:
        await pilot.pause()
        app.delete(songs[1][0], with_file=True)
        await settle(pilot, lambda: app._notifications)
        assert "could not be deleted" in next(iter(app._notifications)).message
        assert names(db) == "ABC"


async def test_quitting_waits_for_changes_to_files(db, songs, monkeypatch):
    written = []

    def slow(db, track_id):
        time.sleep(0.3)
        written.append(db.track(track_id).title)
        return True

    monkeypatch.setattr("hum.ui.app.update_tags", slow)
    app = HumApp(db, player_factory=FakePlayer, scanner_factory=fake_scanner)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("e", "end", "x", "enter")
        await pilot.pause()
        assert written == []
    app.close()
    assert written == ["Ax"]


async def test_the_whole_width_is_used(app, songs):
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        assert app.main.query_one("#main").region.right == 100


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


async def choose(pilot, text):
    """Pick the entry of the open ChoiceDialog that starts with text."""
    await pilot.pause()
    labels = [label for label, _ in pilot.app.screen._choices]
    pilot.app.screen.query_one("OptionList").highlighted = next(i for i, t in enumerate(labels) if t.startswith(text))
    await pilot.press("enter")
    await pilot.pause()


def shown(app):
    return "".join(track.title for track in app.main.songs._tracks)


async def test_find_narrows_the_list(app, db, songs):
    mix, (a, b, _) = songs
    db.edit_track(b, "Gülümse", "Sezen Aksu")
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("f", *"sezen GUL")
        assert shown(app) == "Gülümse"
        assert app.main.query_one("#main").border_subtitle.startswith("1 of 3 songs")
        # keys of the main screen belong to the text here
        await pilot.press("left", "left", "right", "space", "q")
        assert app.main.find.value == "sezen GU qL"
        assert shown(app) == "" and app.playing_id is None
        await pilot.press("backspace", "backspace", "enter", "enter")
        assert app.playing_id == b
        assert len(app.queue) == 3  # the rest of the playlist follows, not just what was found
        await pilot.press("shift+down")
        assert [t.id for t in db.tracks(mix)][:2] == [a, b]
        await pilot.press("escape")
        assert len(shown(app)) == len("AGülümseC") and app.main.songs.track_id == b
        await pilot.press("escape")  # nothing left to close


async def test_find_ends_when_another_list_is_opened(app, songs):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("f", "a", "enter", "tab", "up")
        assert app.main.playlist_id is None and shown(app) != "A"
        assert not app.main.find.has_class("-shown")


async def test_play_next_key(app, db, songs):
    _, (a, b, c) = songs
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter", "down", "down", "x")
        assert app.queue.upcoming == [c]
        assert str(app.main.songs.get_row_at(2)[0]) == "»"
        app.player.finish()
        await pilot.pause()
        assert app.playing_id == c
        app.player.finish()
        await pilot.pause()
        assert app.playing_id == b
        assert names(db, app.main.playlist_id) == "ABC"
        await pilot.press("x", "x")
        assert app.queue.upcoming == []
        await pilot.press("x")
        app.delete(c, with_file=False)
        assert app.queue.upcoming == []


async def test_sleep_timer_pauses(app, songs, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("hum.ui.app.monotonic", lambda: now[0])
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter", "z")
        await choose(pilot, "In 30 minutes")
        now[0] += 60
        app.main.tick()
        assert app.sleep_label() == "29 min" and not app.player.paused
        assert "sleep: 29 min" in app.main.query_one(NowPlaying).render().renderables[0].plain
        now[0] += 29 * 60
        app.main.tick()
        assert app.player.paused and app.sleep is None and app.playing


async def test_sleep_after_this_song(app, songs):
    _, (a, b, _) = songs
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter", "z")
        await choose(pilot, "After this song")
        assert app.sleep_label() == AFTER_SONG
        app.player.finish()
        await pilot.pause()
        assert app.playing_id == b and app.player.paused and app.sleep is None
        await pilot.press("z")
        await choose(pilot, "In 15")
        await pilot.press("z")
        await choose(pilot, "Turn the timer off")
        assert app.sleep is None


async def test_last_song_resumes_paused(db, songs):
    mix, (_, b, c) = songs
    for start in range(2):
        app = HumApp(db, player_factory=FakePlayer, scanner_factory=fake_scanner)
        async with app.run_test() as pilot:
            await pilot.pause()
            if start == 0:
                assert app.playing_id is None
                await pilot.press("down", "enter")
                app.player.position = 42.0
                app.save_position()
            else:
                assert app.playing_id == b
                assert app.player.paused and app.player.position == 42.0
                await pilot.press("space")
                assert not app.player.paused
                await pilot.press("n")
                assert app.playing_id == c and app.player.position == 0.0
                app.stop()
                assert db.get("resume") is None
        app.downloader.stop()
        app.scanner.stop()


@pytest.mark.parametrize("gone", ["file", "track", "playlist"])
async def test_resuming_something_that_is_gone(app, db, songs, tmp_path, gone):
    mix, (a, _, _) = songs
    db.set("resume", {"track": a, "playlist": mix, "position": 5.0})
    if gone == "file":
        (tmp_path / "A.mp3").unlink()
    elif gone == "track":
        db.delete_track(a)
    else:
        db.delete_playlist(mix)
    async with app.run_test() as pilot:
        await pilot.pause()
        assert app.playing_id == (a if gone == "playlist" else None)


async def test_loudness_is_applied_and_can_be_turned_off(app, db, songs):
    db.set_gain(songs[1][0], -6.5)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        assert app.player.gain == -6.5
        await pilot.press("comma")
        await choose(pilot, "Play all songs equally loud: on")
        assert app.player.gain == 0.0 and db.get("normalize") is False
        await choose(pilot, "Play all songs equally loud: off")
        assert app.player.gain == -6.5


async def test_theme_is_previewed_and_saved(app, db, songs):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter", "comma")
        await choose(pilot, "Theme: hum")
        await pilot.press("down")
        await pilot.pause()
        assert app.theme == "catppuccin-mocha-mauve"
        assert "#cba6f7" in app.main.songs.get_row_at(0)[1].style.lower()
        await pilot.press("escape")
        await pilot.pause()
        assert app.theme == "hum"
        await choose(pilot, "Theme: hum")
        await choose(pilot, "Catppuccin Mocha Mauve")
        assert db.get("theme") == "catppuccin-mocha-mauve"
        assert isinstance(app.screen, ChoiceDialog)


async def test_unknown_theme_falls_back(db):
    db.set("theme", "gone")
    app = HumApp(db, player_factory=FakePlayer, scanner_factory=fake_scanner)
    assert app.theme == "hum"


class FakeControls:
    def __init__(self):
        self.states, self.jumps = [], []

    async def connect(self, command, position):
        self.command, self.position = command, position
        return self

    def update(self, state):
        self.states.append(state)

    def seeked(self, position):
        self.jumps.append(position)

    def close(self):
        pass


async def test_media_controls(db, songs):
    _, (a, b, _) = songs
    controls = FakeControls()
    app = HumApp(db, FakePlayer, scanner_factory=fake_scanner, media_controls=controls.connect)
    async with app.run_test() as pilot:
        await pilot.pause()

        async def command(*call):
            controls.command(*call)
            await pilot.pause()
            app.main.tick()
            return controls.states[-1]

        assert (await command("pause")).status == "Stopped"
        state = await command("play")
        assert (state.status, state.track_id, state.title, state.artist) == ("Playing", a, "A", "Artist")
        assert (await command("play")).status == "Playing"
        assert (await command("toggle_pause")).status == "Paused"
        assert (await command("pause")).status == "Paused"
        assert (await command("next")).track_id == b
        assert (await command("previous")).track_id == a
        assert (await command("volume", 35)).volume == db.get("volume") == 35
        assert (await command("shuffle", True)).shuffle
        assert (await command("repeat", "one")).repeat == "one"
        assert controls.jumps == []
        await command("seek", 30.0)
        assert controls.jumps == [30.0] and controls.position() == 30.0
        await command("quit")
    assert app._exit
    app.downloader.stop()
    app.scanner.stop()


async def test_cover_in_the_media_controls(db, songs, tmp_path):
    _, (a, _, _) = songs
    controls = FakeControls()
    app = HumApp(
        db,
        FakePlayer,
        scanner_factory=fake_scanner,
        media_controls=controls.connect,
        cover_file=lambda track: tmp_path / "a b.jpg" if track.id == a else None,
    )

    def art():
        app.main.tick()
        return controls.states[-1].art

    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        await settle(pilot, lambda: art() == (tmp_path / "a b.jpg").as_uri())
        await pilot.press("n")
        assert art() == ""  # not the one of the song before
        await pilot.press("p")
        await settle(pilot, art)
        db.set("cover", False)
        app.update_cover()
        assert art() == ""
    app.downloader.stop()
    app.scanner.stop()


async def test_hum_works_without_a_session_bus(db, songs):
    async def connect(command, position):
        raise OSError("no bus")

    app = HumApp(db, FakePlayer, scanner_factory=fake_scanner, media_controls=connect)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        assert app.playing_id
    app.downloader.stop()
    app.scanner.stop()


async def test_followed_playlists_are_marked(app, db, songs):
    for name in ("Short", "A playlist with quite a long name"):
        db.follow(db.create_playlist(name), "PL1")
    async with app.run_test() as pilot:
        await pilot.pause()
        rows = [str(option.prompt) for option in app.main.sidebar.options]
        assert [row.count("↻") for row in rows] == [0, 0, 1, 1, 0]
        assert "Short ↻" in rows[2] and "… ↻" in rows[3]
