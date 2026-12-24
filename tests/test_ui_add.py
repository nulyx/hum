"""The add dialog and the settings. Calls to YouTube are faked."""

import threading

import pytest
from test_downloader import fake_fetch
from test_ui import FakePlayer, choose, fake_scanner

from hum import youtube
from hum.db import ERROR, READY
from hum.downloader import Downloader
from hum.ui.app import HumApp
from hum.ui.dialogs import AddDialog, ResultList
from hum.youtube import Video

RESULTS = [Video(letter * 11, f"Song {letter} [Live]", "Channel", 60) for letter in "abc"]
RESULTS.append(Video("ddddddddddd", "Stream", "Channel", live=True))


@pytest.fixture
def app(db, tmp_path):
    db.set("music_dir", str(tmp_path / "music"))
    db.set("last_playlist", db.create_playlist("Mix"))

    def downloader(db, _work_dir, on_change):
        return Downloader(db, tmp_path / "work", on_change, fake_fetch)

    app = HumApp(db, player_factory=FakePlayer, downloader_factory=downloader, scanner_factory=fake_scanner)
    yield app
    app.downloader.stop()
    app.scanner.stop()


async def settle(pilot, condition):
    """Wait for a background job to finish."""
    for _ in range(200):
        await pilot.pause(0.01)
        if condition():
            return
    raise AssertionError("timed out")


async def type_and_enter(pilot, text):
    await pilot.press("slash")
    await pilot.pause()
    pilot.app.screen.query_one("Input").value = text
    await pilot.press("enter")


def all_ready(db, count):
    return lambda: len(db.tracks()) == count and all(t.status == READY for t in db.tracks())


async def test_video_link_downloads_immediately(app, db):
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "https://youtu.be/aaaaaaaaaaa")
        await pilot.pause()
        assert app.screen is app.main
        await settle(pilot, all_ready(db, 1))
        (track,) = db.tracks(app.main.playlist_id)
        assert (track.title, track.artist) == ("Song a", "Artist")


async def test_search_and_multi_select(app, db, monkeypatch):
    monkeypatch.setattr(youtube, "search", lambda text: RESULTS)
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "some song")
        await settle(pilot, lambda: app.screen.query_one(ResultList).display)
        await pilot.press("space", "down", "down", "space", "enter")
        await settle(pilot, all_ready(db, 2))
        assert {t.youtube_id for t in db.tracks(app.main.playlist_id)} == {"a" * 11, "c" * 11}


async def test_enter_without_selection_takes_highlighted(app, db, monkeypatch):
    monkeypatch.setattr(youtube, "search", lambda text: RESULTS)
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "some song")
        await settle(pilot, lambda: app.screen.query_one(ResultList).display)
        await pilot.press("down", "enter")
        await settle(pilot, all_ready(db, 1))
        assert db.tracks()[0].youtube_id == "b" * 11


async def test_old_search_does_not_replace_new_one(app, monkeypatch):
    gate = threading.Event()

    def search(text):
        if text == "slow":
            gate.wait(5)
            return RESULTS[:1]
        return RESULTS[1:3]

    monkeypatch.setattr(youtube, "search", search)
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "slow")
        app.screen.query_one("Input").value = "fast"
        await pilot.press("enter")
        results = app.screen.query_one(ResultList)
        await settle(pilot, lambda: results.display)
        gate.set()
        await pilot.pause(0.05)
        assert results.option_count == 2


async def test_playlist_asks_with_count(app, db, monkeypatch):
    monkeypatch.setattr(youtube, "fetch_playlist", lambda playlist_id: ("Summer", RESULTS[:3]))
    async with app.run_test() as pilot:
        await pilot.pause()
        db.add_track("Old", youtube_id="a" * 11, path="/missing.opus")
        await type_and_enter(pilot, "https://www.youtube.com/playlist?list=PL123")
        await settle(pilot, lambda: not isinstance(app.screen, AddDialog))
        assert "“Summer”: 2 songs to download" in str(app.screen.query_one(".title").render())
        assert "1 already in your library" in str(app.screen.query_one(".message").render())
        await choose(pilot, "Cancel")
        assert len(db.tracks()) == 1
        assert isinstance(app.screen, AddDialog)


async def test_search_error_is_shown(app, monkeypatch):
    def search(text):
        raise OSError("Temporary failure in name resolution")

    monkeypatch.setattr(youtube, "search", search)
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "some song")
        await settle(pilot, lambda: "No internet" in str(app.screen.query_one("#status").render()))


async def test_local_folder(app, db, tmp_path):
    folder = tmp_path / "local"
    folder.mkdir()
    for name in ("a.mp3", "b.flac", "notes.txt"):
        (folder / name).write_bytes(b"x")
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, str(folder))
        await settle(pilot, lambda: not isinstance(app.screen, AddDialog))
        await pilot.press("enter")
        await settle(pilot, lambda: app.screen is app.main)
        assert sorted(t.title for t in db.tracks(app.main.playlist_id)) == ["a", "b"]
        assert (folder / "a.mp3").exists()


async def test_other_target_list_and_folder(app, db, tmp_path):
    other = db.create_playlist("Other")
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("slash", "ctrl+t", "down", "down", "enter")
        await pilot.pause()
        await pilot.press("ctrl+t", "up", "enter")  # last choice: Change folder
        await pilot.pause()
        app.screen.query_one("Input").value = str(tmp_path / "other")
        await pilot.press("enter")
        await pilot.pause()
        app.screen.query_one("Input").value = "youtu.be/aaaaaaaaaaa"
        await pilot.press("enter")
        await settle(pilot, all_ready(db, 1))
        assert db.tracks(app.main.playlist_id) == []
        (track,) = db.tracks(other)
        assert track.path.startswith(str(tmp_path / "other"))


async def test_failed_download_can_be_retried(app, db):
    async with app.run_test() as pilot:
        await pilot.pause()
        track_id = db.add_track("X", youtube_id="a" * 11, folder=str(app.music_dir))
        db.add_to_playlist(app.main.playlist_id, track_id)
        db.set_error(track_id, "The video is private.")
        app.library_changed()
        await pilot.press("enter")
        await pilot.pause()
        assert "The video is private." in str(app.screen.query_one(".message").render())
        await pilot.press("escape")
        assert db.track(track_id).status == ERROR
        await pilot.press("t")
        await settle(pilot, all_ready(db, 1))


async def test_settings(app, db, tmp_path):
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("comma", "enter")
        await pilot.pause()
        assert db.get("audio_format") == "mp3"
        await pilot.press("down", "enter")
        await pilot.pause()
        app.screen.query_one("Input").value = "relative/path"
        await pilot.press("enter")
        await pilot.pause()
        assert "full path" in str(app.screen.query_one(".problem").render())
        app.screen.query_one("Input").value = str(tmp_path / "new")
        await pilot.press("enter")
        await pilot.pause()
        assert app.music_dir == tmp_path / "new"
        await pilot.press("escape", "escape")
        assert app.screen is app.main


async def test_dialogs_fit_a_small_terminal(app, db, monkeypatch):
    def fits():
        dialog, hint = app.screen.query_one(".dialog").content_region, app.screen.query_one(".hint").region
        return dialog.contains_region(hint) and hint.height == 1 and dialog.bottom <= 24

    monkeypatch.setattr(youtube, "search", lambda text: [Video(str(n) * 11, f"Song {n}") for n in range(10)])
    for number in range(30):
        db.create_playlist(f"List {number}")
    db.add_track("Song", path="/missing.opus")
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "some song")
        results = app.screen.query_one(ResultList)
        await settle(pilot, lambda: results.size.height == 10 and fits())
        await pilot.press("space", "ctrl+t")
        await settle(pilot, lambda: not isinstance(app.screen, AddDialog) and fits())


URL = "https://www.youtube.com/playlist?list=PL123"


async def test_new_playlist_follows_youtube(app, db, monkeypatch):
    online = RESULTS[:2]
    monkeypatch.setattr(youtube, "fetch_playlist", lambda playlist_id: ("Mix", list(online)))
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, URL)
        await settle(pilot, lambda: hasattr(app.screen, "_choices"))
        await choose(pilot, "Download into a new playlist")
        await settle(pilot, all_ready(db, 2))
        playlist = db.playlist(app.main.playlist_id)
        assert (playlist.name, playlist.youtube_id, playlist.count) == ("Mix (2)", "PL123", 2)  # "Mix" was taken

        removed = db.tracks(playlist.id)[0]
        db.remove_from_playlist(playlist.id, removed.id)
        online.append(RESULTS[2])
        await pilot.press("u")
        await settle(pilot, all_ready(db, 3))
        # the new song arrives, the one the user removed does not come back
        assert {t.youtube_id for t in db.tracks(playlist.id)} == {"b" * 11, "c" * 11}

        said = []
        monkeypatch.setattr(app, "say", lambda message, severity="": said.append(message))
        app.main.open_playlist(None)
        await pilot.press("u")
        await settle(pilot, lambda: len(said) == 2)
        assert said[-1] == "Mix (2): no new songs."


async def test_linking_an_existing_playlist(app, db, monkeypatch):
    monkeypatch.setattr(youtube, "fetch_playlist", lambda playlist_id: ("Summer", RESULTS[:3]))
    async with app.run_test() as pilot:
        await pilot.pause()
        mix = app.main.playlist_id
        await pilot.press("tab", "e")
        await pilot.pause()
        link = app.screen.query("Input").last()
        link.value = "https://youtu.be/aaaaaaaaaaa"
        await pilot.press("enter")
        assert app.screen is not app.main  # not a playlist link
        link.value = URL
        await pilot.press("enter")
        await pilot.pause()
        assert db.playlist(mix).youtube_id == "PL123"
        await pilot.press("u")
        await settle(pilot, lambda: hasattr(app.screen, "_choices"))
        assert app.screen._title == "Get the songs of “Summer”?"
        await choose(pilot, "Add 3 songs")
        await settle(pilot, all_ready(db, 3))
        assert db.playlist(mix).count == 3


async def test_listening_to_a_search_result(app, db, tmp_path, monkeypatch):
    path = tmp_path / "a.mp3"
    path.write_bytes(b"x")
    db.add_track("Library song", path=path)
    db.set("last_playlist", None)
    monkeypatch.setattr(youtube, "search", lambda text: RESULTS)
    monkeypatch.setattr(youtube, "stream", lambda video_id: (f"https://stream/{video_id}", {"User-Agent": "x"}))
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        assert not app.player.paused
        await type_and_enter(pilot, "some song")
        await settle(pilot, lambda: app.screen.query_one(ResultList).display)
        dialog = app.screen
        await pilot.press("p")
        await settle(pilot, lambda: dialog._listener and dialog._listener.entry)
        listener = dialog._listener
        assert app.player.paused and listener.played == ["https://stream/" + "a" * 11]
        await pilot.press("right")
        assert (listener.position, app.player.position) == (10, 0)
        await pilot.press("down", "p")
        await settle(pilot, lambda: len(listener.played) == 2)
        assert app.player.paused
        await pilot.press("p")  # again: stop, the music goes on
        assert listener.entry is None and not app.player.paused

        await pilot.press("p")
        await settle(pilot, lambda: len(listener.played) == 3)
        listener.finish()
        await pilot.pause()
        assert not app.player.paused

        await pilot.press("p")
        await settle(pilot, lambda: len(listener.played) == 4)
        app.post_message(app.MediaCommand("toggle_pause"))  # a media key silences everything
        await pilot.pause()
        assert listener.entry is None and app.player.paused

        app.player.toggle_pause()
        await pilot.press("p")
        await settle(pilot, lambda: len(listener.played) == 5)
        await pilot.press("escape")
        await pilot.pause()
        assert app.screen is app.main and not app.player.paused
        assert len(db.tracks()) == 1  # nothing was downloaded


async def test_failed_preview_lets_the_music_go_on(app, db, tmp_path, monkeypatch):
    path = tmp_path / "a.mp3"
    path.write_bytes(b"x")
    db.add_track("Library song", path=path)
    db.set("last_playlist", None)

    def stream(video_id):
        raise OSError("no connection")

    monkeypatch.setattr(youtube, "search", lambda text: RESULTS)
    monkeypatch.setattr(youtube, "stream", stream)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        await type_and_enter(pilot, "some song")
        await settle(pilot, lambda: app.screen.query_one(ResultList).display)
        await pilot.press("p")
        await settle(pilot, lambda: app.screen.query_one("#status").has_class("problem"))
        assert not app.player.paused


def many(count):
    return [Video(f"video{number:06}", f"Song {number}", "Channel", 60) for number in range(count)]


async def test_more_results_load_at_the_end(app, monkeypatch):
    taken = []

    def search(text):
        for video in many(50):
            taken.append(video)
            yield video

    monkeypatch.setattr(youtube, "search", search)
    monkeypatch.setattr(youtube, "stream", lambda video_id: ("https://stream", {}))
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "some song")
        results = app.screen.query_one(ResultList)
        await settle(pilot, lambda: results.display)
        await pilot.press("space", "down", "down")
        assert results.option_count == len(taken) == 20  # nothing is loaded before it is needed
        await pilot.press("end", "p")  # listening does not get in the way
        await settle(pilot, lambda: results.option_count == 40)
        assert results.highlighted == 19 and results.selected == many(1)
        await pilot.press("end")
        await settle(pilot, lambda: results.option_count == 50)
        await pilot.press("end", "down")
        assert results.highlighted == 49
        assert [option.value for option in results.options] == many(50)


async def test_more_results_load_with_the_mouse_wheel(app, monkeypatch):
    monkeypatch.setattr(youtube, "search", lambda text: many(30))
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "some song")
        results = app.screen.query_one(ResultList)
        await settle(pilot, lambda: results.display)
        await pilot.pause()
        results.scroll_end(animate=False)
        await settle(pilot, lambda: results.option_count == 30)
        assert results.highlighted == 0


async def test_error_while_loading_more_keeps_the_results(app, monkeypatch):
    def search(text):
        yield from many(20)
        raise OSError("Temporary failure in name resolution")

    monkeypatch.setattr(youtube, "search", search)
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "some song")
        results = app.screen.query_one(ResultList)
        await settle(pilot, lambda: results.display)
        await pilot.press("end")
        await settle(pilot, lambda: "No internet" in str(app.screen.query_one("#status").render()))
        assert results.option_count == 20
