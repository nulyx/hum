"""Queue screen, gapless playback, covers, visualizer, shortcuts, m3u, Spotify and playlist search."""

import asyncio
import threading
from base64 import b64decode
from io import BytesIO

import pytest
from PIL import Image
from test_ui import FakePlayer, app, choose, fake_scanner, names, songs  # noqa: F401
from test_ui_add import RESULTS, all_ready, many, settle, type_and_enter
from test_ui_add import app as add_app  # noqa: F401
from textual.drivers.headless_driver import HeadlessDriver
from textual.widget import Widget

from hum import spotify, youtube
from hum.spotify import Song
from hum.ui import images
from hum.ui.app import AFTER_SONG, HumApp
from hum.ui.dialogs import HELP, AddDialog, HelpDialog, KeyDialog, PlaylistResults, QueueDialog, ResultList
from hum.ui.jobs import JobDone
from hum.ui.keys import ACTIONS, Keys, key_label
from hum.ui.widgets import Cover, Shortcuts, Visualizer
from hum.youtube import PlaylistInfo

# --- what follows ---


def near_end(app):
    app.player.duration = 100.0
    app.player.position = 95.0
    app.main.tick()
    return app.player.prepared


async def test_next_song_is_prepared_near_the_end(app, db, songs):  # noqa: F811
    _, (a, b, c) = songs
    paths = [db.track(track_id).path for track_id in (a, b, c)]
    db.set_gain(b, -3.0)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        app.player.duration = 100.0
        app.main.tick()
        assert app.player.prepared is None  # too early
        assert near_end(app) == (paths[1], -3.0, 0.0)
        app.queue.play_next(c)
        assert near_end(app)[0] == paths[2]  # follows changes of the queue
        app.queue.play_next(c)
        db.set("crossfade", 4)
        assert near_end(app) == (paths[1], -3.0, 4.0)
        db.set("crossfade", 60)
        assert near_end(app) == (paths[1], -3.0, 33.3)  # not longer than a third of the song
        app.sleep = AFTER_SONG
        assert near_end(app) is None
        app.sleep = None
        app.queue.repeat = "one"
        assert near_end(app)[0] == paths[0]
        app.queue.repeat = "off"
        await pilot.press("n", "n")
        assert near_end(app) is None  # nothing follows the last song


async def test_missing_file_is_not_prepared(app, songs, tmp_path):  # noqa: F811
    (tmp_path / "B.mp3").unlink()
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        assert near_end(app) is None


# --- queue screen ---


def rows(dialog):
    return "".join(("»" if picked else "") + dialog.app.db.track(track).title for track, _, picked in dialog.list.rows)


async def test_queue_screen(app, db, songs):  # noqa: F811
    _, (a, b, c) = songs
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("w")
        await pilot.pause()
        assert rows(app.screen) == "" and "Nothing" in str(app.screen.query_one("#status").render())
        await pilot.press("w")
        assert app.screen is app.main
        await pilot.press("enter", "down", "down", "x", "w")
        await pilot.pause()
        dialog = app.screen
        assert isinstance(dialog, QueueDialog) and rows(dialog) == "»CBC"
        await pilot.press("down", "x")  # B as well
        assert rows(dialog) == "»C»BBC"
        await pilot.press("shift+up")
        assert rows(dialog) == "»B»CBC" and app.queue.upcoming == [b, c]
        await pilot.press("shift+up")  # already the first
        await pilot.press("x")
        assert rows(dialog) == "»CBC"
        app.player.finish()  # the queue moves on while it is open
        await pilot.pause()
        dialog.update()
        assert app.playing_id == c and rows(dialog) == "BC"
        await pilot.press("end", "enter")
        await pilot.pause()
        assert app.playing_id == c and rows(dialog) == "" and app.queue.next() is None


async def test_playing_a_picked_song_from_the_queue(app, songs):  # noqa: F811
    _, (a, b, c) = songs
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter", "down", "x", "down", "x", "w", "down", "enter")
        assert app.playing_id == c and app.queue.upcoming == [b]
        await pilot.press("escape", "n")
        assert app.playing_id == b


# --- shortcuts ---


def test_keys():
    keys = Keys({"next": "j", "gone": "k", "pause": "enter"})
    assert (keys["next"], keys["pause"]) == ("j", "space")  # what no longer fits is ignored
    assert keys.label("next", "previous") == "j p"
    keys.change("next", "p")
    assert (keys["next"], keys["previous"]) == ("p", "j")  # swapped
    keys.change("next", "n")
    assert (keys["next"], keys["previous"]) == ("n", "j")
    keys.change("quieter", "plus")
    assert keys["louder"] == "minus"
    keys.change("quieter", "minus")
    assert keys.custom == {"previous": "j", "louder": "plus"}
    assert Keys({"next": "x"}).custom == {}  # used twice
    assert len({key for action in ACTIONS for key in action.key.split(",")}) == len(ACTIONS) + 1
    labels = [key_label(key) for key in ("slash", "shift+up", "ctrl+x", "f5", "D", "question_mark", "space", "ğ")]
    assert labels == ["/", "Shift+↑", "Ctrl+X", "F5", "D", "?", "Space", "ğ"]


async def test_changing_a_shortcut(app, db, songs):  # noqa: F811
    _, (a, b, _) = songs
    async with app.run_test(size=(140, 30)) as pilot:
        await pilot.pause()
        await pilot.press("enter", "comma")
        await choose(pilot, "Keyboard shortcuts")
        labels = [label for label, _ in app.screen._choices]
        app.screen.query_one("OptionList").highlighted = next(i for i, t in enumerate(labels) if "next song" in t)
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app.screen, KeyDialog)
        await pilot.press("tab")
        assert "cannot be used" in str(app.screen.query_one(".problem").render())
        await pilot.press("x")  # belonged to "play next"
        await pilot.pause()
        assert db.get("keys") == {"next": "x", "play_next": "n"}
        await pilot.press("escape", "escape")
        await pilot.pause()
        assert app.screen is app.main
        assert "x p next/previous" in app.main.query_one(Shortcuts).render().plain
        await pilot.press("x")
        assert app.playing_id == b
        await pilot.press("n")
        assert app.queue.upcoming == [a]

        await pilot.press("comma")
        await choose(pilot, "Keyboard shortcuts")
        await choose(pilot, "Reset all")
        assert db.get("keys") == {}
        await pilot.press("escape", "escape", "n")
        assert app.playing_id == a


async def test_changed_keys_do_not_work_while_typing(db, songs):  # noqa: F811
    db.set("keys", {"seek_forward": "h", "move_down": "j"})
    app = HumApp(db, player_factory=FakePlayer, scanner_factory=fake_scanner)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter", "h", "right")
        assert app.player.position == 5
        await pilot.press("f", "h", "j")
        assert app.main.find.value == "hj" and app.player.position == 5
        await pilot.press("escape", "j")
        assert names(db, songs[0]) == "BAC"
    app.downloader.stop()
    app.scanner.stop()


async def test_help_shows_the_keys(db, songs):  # noqa: F811
    db.set("keys", {"shuffle": "ctrl+x"})
    ids = {action_id for _, entries in HELP for key, _ in entries if not isinstance(key, str) for action_id in key}
    assert ids == {action.id for action in ACTIONS}  # nothing is missing in the help
    app = HumApp(db, player_factory=FakePlayer, scanner_factory=fake_scanner)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("question_mark")
        await pilot.pause()
        assert isinstance(app.screen, HelpDialog)
        assert "Ctrl+X     shuffle" in str(app.screen.query_one("Static").render())
    app.downloader.stop()
    app.scanner.stop()


# --- cover and visualizer ---


class FakeImage(Widget):
    image = None


async def test_cover(db, songs):  # noqa: F811
    _, (a, b, _) = songs
    gate = threading.Event()
    pictures = {"A": Image.new("RGB", (640, 360)), "B": Image.new("RGB", (640, 360)), "D": Image.new("RGB", (9, 9))}

    def load(track):
        if track.id == a:
            gate.wait(5)
        return pictures.get(track.title)

    app = HumApp(db, FakePlayer, scanner_factory=fake_scanner, image_widget=FakeImage, load_cover=load)
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause()
        cover, image = app.main.query_one(Cover), app.main.query_one(FakeImage)
        assert not cover.display
        await pilot.press("enter", "n")
        await settle(pilot, lambda: image.image is pictures["B"])
        gate.set()
        await pilot.pause(0.05)
        assert image.image is pictures["B"] and cover.has_class("-shown")  # the late one of A is ignored
        for lines, room in ((26, True), (25, False)):
            await pilot.resize_terminal(100, lines)
            await pilot.pause()
            assert cover.has_class("-shown") is room
        cover.show(pictures["D"])  # a square one is higher
        for lines, room in ((32, True), (31, False)):
            await pilot.resize_terminal(100, lines)
            await pilot.pause()
            assert cover.has_class("-shown") is room
        await pilot.resize_terminal(100, 40)
        await pilot.press("n")
        await settle(pilot, lambda: not cover.has_class("-shown"))  # C has none
        await pilot.press("p")
        await settle(pilot, lambda: cover.has_class("-shown"))
        await pilot.press("comma")
        await choose(pilot, "Thumbnail: on")
        assert not cover.has_class("-shown") and db.get("cover") is False
    app.downloader.stop()
    app.scanner.stop()


async def test_picture_in_kitty(db, songs, monkeypatch):  # noqa: F811
    written = []

    def write(_driver, data):
        if "\x1b_G" in data:
            written.append(data)

    monkeypatch.setattr(HeadlessDriver, "write", write)
    monkeypatch.setattr(images, "cell_size", lambda: (10, 20))
    app = HumApp(
        db,
        FakePlayer,
        scanner_factory=fake_scanner,
        image_widget=images.KittyImage,
        load_cover=lambda track: Image.effect_noise((640, 360), 50) if track.title != "C" else None,
    )
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause()
        await pilot.press("enter")
        await settle(pilot, lambda: written and ",p=1," in written[-1])
        *parts, put = written
        assert "a=t,f=100" in parts[0] and "m=1" in parts[0] and "m=0" in parts[-1] and len(parts) > 1
        data = b64decode("".join(part.split(";", 1)[1][:-2] for part in parts))
        assert Image.open(BytesIO(data)).size == (260, 140)
        region = app.main.query_one(images.KittyImage).region
        assert region.size == (26, 7)
        assert f"\x1b[{region.y + 1};{region.x + 1}H\x1b_Ga=p," in put and "c=26,r=7" in put
        written.clear()
        await pilot.pause(0.25)
        assert not written  # nothing has changed
        await pilot.press("question_mark")  # a dialog must not be covered
        await settle(pilot, lambda: written)
        assert len(written) == 1 and "a=d,d=i" in written.pop()
        await pilot.press("escape")
        await settle(pilot, lambda: written)
        assert len(written) == 1 and "a=p" in written.pop()  # the picture is not sent again
        await pilot.resize_terminal(100, 36)
        # it may be drawn once more at the old place, before the new layout is there
        await settle(pilot, lambda: written and f"\x1b[{region.y - 3};" in written[-1])
        written.clear()
        await pilot.press("n")
        await settle(pilot, lambda: written and "a=p" in written[-1])
        assert "a=d,d=I" in written[0]  # the picture before is freed
        written.clear()
        await pilot.press("n")  # C has none
        await settle(pilot, lambda: written)
        assert "a=d,d=I" in written[-1]
    app.downloader.stop()
    app.scanner.stop()


async def test_cover_unsupported(db, songs):  # noqa: F811
    def load(track):
        raise AssertionError("no cover is needed")

    app = HumApp(db, FakePlayer, scanner_factory=fake_scanner, image_widget=None, load_cover=load)
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause()
        cover = app.main.query_one(Cover)
        assert not cover.display  # nothing plays
        await pilot.press("enter")
        await pilot.pause()
        assert cover.display and cover.size.height == 1
        assert str(cover.query_one("Static").render()) == "Thumbnail: unsupported"
        await pilot.press("comma")
        await choose(pilot, "Thumbnail: unsupported by this terminal")
        await pilot.pause()
        assert not cover.display and db.get("cover") is False  # the note can be turned off
    app.downloader.stop()
    app.scanner.stop()


async def test_visualizer(app, db, songs, monkeypatch):  # noqa: F811
    asked, closed = [], []

    class FakeSamples:
        def __init__(self, path):
            self.path = path

        def at(self, position):
            asked.append(self.path)
            return [1]

        def close(self):
            closed.append(self.path)

    monkeypatch.setattr("hum.spectrum.Samples", FakeSamples)
    monkeypatch.setattr("hum.spectrum.bars", lambda samples, number: [1.0] * number)
    async with app.run_test() as pilot:
        await pilot.pause()
        visualizer = app.main.query_one(Visualizer)
        await pilot.press("enter")
        await pilot.pause(0.15)
        assert not visualizer.display and not asked  # costs nothing while it is off
        await pilot.press("v")
        await settle(pilot, lambda: "██ ██" in visualizer.render().plain)
        assert db.get("visualizer") and visualizer.size.height == 5
        await pilot.press("space")
        await settle(pilot, lambda: not visualizer.render().plain.strip())  # sinks while paused
        await pilot.press("n", "v")
        assert not visualizer.display and closed


# --- m3u ---


async def test_export_and_import(app, db, songs, tmp_path):  # noqa: F811
    mix, _ = songs
    db.set("music_dir", str(tmp_path / "music"))
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("E")
        await pilot.pause()
        assert app.screen.query_one("Input").value == str(tmp_path / "music" / "Mix.m3u8")
        app.screen.query_one("Input").value = str(tmp_path / "out" / "mine")
        await pilot.press("enter")
        file = tmp_path / "out" / "mine.m3u8"
        await settle(pilot, file.exists)
        before = file.read_text("utf-8")
        assert before.count("#EXTINF") == 3

        db.remove_from_playlist(mix, songs[1][0])
        app.library_changed()
        for answer in ("Cancel", "Replace"):
            await pilot.press("E")
            await pilot.pause()
            app.screen.query_one("Input").value = str(file)
            await pilot.press("enter")
            await choose(pilot, answer)
            if answer == "Replace":
                await settle(pilot, lambda: file.read_text("utf-8") != before)
            assert (file.read_text("utf-8") == before) == (answer == "Cancel")

        file.write_text(before + "gone.mp3\nhttp://radio.example/x\n", "utf-8")
        await type_and_enter(pilot, str(file))
        await settle(pilot, lambda: not isinstance(app.screen, AddDialog))
        message = str(app.screen.query_one(".message").render())
        assert "Not found: gone.mp3" in message and "1 link to other sites" in message
        await choose(pilot, "Into a new playlist “Mix”")
        assert app.screen is app.main
        assert db.playlist(app.main.playlist_id).name == "Mix (2)"
        assert names(db, app.main.playlist_id) == "ABC" and len(db.tracks()) == 3


async def test_import_keeps_the_order_with_youtube(add_app, db, tmp_path):  # noqa: F811
    app = add_app  # noqa: F811
    (tmp_path / "x.mp3").write_bytes(b"x")
    file = tmp_path / "list.m3u"
    file.write_text(f"https://youtu.be/{'a' * 11}\nx.mp3\n#EXTINF:5,B\nhttps://youtu.be/{'b' * 11}\n")
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, str(file))
        await settle(pilot, lambda: not isinstance(app.screen, AddDialog))
        await choose(pilot, "Add to Mix")
        await settle(pilot, all_ready(db, 3))
        assert [t.youtube_id and t.youtube_id[0] for t in db.tracks(app.main.playlist_id)] == ["a", None, "b"]


# --- Spotify and playlist search ---


async def test_spotify_playlist(add_app, db, monkeypatch):  # noqa: F811
    app = add_app  # noqa: F811
    found = [Song("One", "A", 60), Song("Two", "B", 60), Song("Lost", "C", 60)]
    monkeypatch.setattr(spotify, "fetch", lambda value: ("Summer", found))
    monkeypatch.setattr(
        youtube,
        "search",
        lambda text: [] if "Lost" in text else [youtube.Video(text[-3:].lower() * 3 + "xx", f"{text} (HD)", "Z", 61)],
    )
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "https://open.spotify.com/playlist/abc")
        await settle(pilot, lambda: hasattr(app.screen, "_choices"))
        assert "“Summer”: found 2 of 3 songs" in str(app.screen.query_one(".title").render())
        assert "Not found: C - Lost" in str(app.screen.query_one(".message").render())
        await choose(pilot, "Download into a new playlist")
        await settle(pilot, all_ready(db, 2))
        tracks = db.tracks(app.main.playlist_id)
        # the names of Spotify stay, although the download reports others
        assert [(t.title, t.artist) for t in tracks] == [("One", "A"), ("Two", "B")]
        assert db.playlist(app.main.playlist_id).name == "Summer"


async def test_searching_for_playlists(add_app, db, monkeypatch):  # noqa: F811
    app = add_app  # noqa: F811
    lists = [PlaylistInfo(f"PL{n}", f"Hits [{n}]", "Someone", n) for n in range(25)]
    searched = []
    monkeypatch.setattr(youtube, "search", lambda text: searched.append(text) or RESULTS)
    monkeypatch.setattr(youtube, "search_playlists", lambda text: searched.append(text) or iter(lists))
    monkeypatch.setattr(youtube, "fetch_playlist", lambda playlist_id: (playlist_id, RESULTS[:2]))
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "hits")
        await settle(pilot, lambda: app.screen.query_one(ResultList).display)
        await pilot.press("ctrl+l")
        results = app.screen.query_one(PlaylistResults)
        await settle(pilot, lambda: results.display)
        assert searched == ["hits", "hits"] and not app.screen.query_one(ResultList).display
        assert results.option_count == 20
        await pilot.press("end")
        await settle(pilot, lambda: results.option_count == 25)
        await pilot.press("home", "down", "enter")
        await settle(pilot, lambda: hasattr(app.screen, "_choices"))
        assert "“PL1”: 2 songs" in str(app.screen.query_one(".title").render())
        await choose(pilot, "Cancel")
        await pilot.press("ctrl+l")
        await settle(pilot, lambda: app.screen.query_one(ResultList).display)


# --- faster previews ---


async def test_next_result_is_loaded_while_listening(add_app, monkeypatch):  # noqa: F811
    app = add_app  # noqa: F811
    gates = {video.id: threading.Event() for video in many(4)}
    asked = []

    def stream(video_id):
        asked.append(video_id)
        assert gates[video_id].wait(5)
        if asked.count("video000002") == 1 and video_id == "video000002":
            raise OSError("no connection")
        return f"https://stream/{video_id}", {}

    monkeypatch.setattr(youtube, "search", lambda text: many(4))
    monkeypatch.setattr(youtube, "stream", stream)
    first, second, third, _ = ids = list(gates)
    async with app.run_test() as pilot:
        await pilot.pause()
        await type_and_enter(pilot, "x")
        await settle(pilot, lambda: app.screen.query_one(ResultList).display)
        dialog = app.screen
        await pilot.press("p")
        await pilot.pause(0.05)
        assert asked == [first]  # the one the user waits for comes first
        gates[first].set()
        await settle(pilot, lambda: asked == [first, second])
        listener = dialog._listener
        await pilot.press("down", "p")  # still loading: waits for it instead of asking again
        assert listener.entry is None
        gates[second].set()
        await settle(pilot, lambda: listener.entry and len(listener.played) == 2)
        gates[third].set()
        await settle(pilot, lambda: dialog._streams[third].done())
        assert asked == ids[:3]
        await pilot.press("down", "p")  # getting it ready had failed, so it is asked for once more
        await settle(pilot, lambda: len(listener.played) == 3)
        assert asked == [*ids[:3], third] or asked == [*ids[:3], third, ids[3]]
        gates[ids[3]].set()
        await settle(pilot, lambda: ids[3] in dialog._streams and dialog._streams[ids[3]].done())
        await pilot.press("down", "p")
        assert len(listener.played) == 4  # at once
        await pilot.press("p", "p")
        assert len(listener.played) == 5 and asked.count(ids[3]) == 1


@pytest.mark.parametrize("size", [(80, 24), (140, 45)])
async def test_new_dialogs_fit(app, db, songs, size):  # noqa: F811
    def fits():
        dialog, hint = app.screen.query_one(".dialog").content_region, app.screen.query_one(".hint").region
        return dialog.contains_region(hint) and hint.height == 1 and dialog.bottom <= size[1]

    for number in range(40):
        db.add_to_playlist(songs[0], db.add_track(f"Song {number}", path=songs and __file__ + str(number)))
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        await pilot.press("enter", "w")
        await settle(pilot, fits)
        assert app.screen.list.virtual_size.height == app.screen.list.option_count  # one line each
        await pilot.press("escape", "comma")
        await settle(pilot, fits)
        await choose(pilot, "Crossfade")
        await settle(pilot, fits)
        await choose(pilot, "4 seconds")
        assert db.get("crossfade") == 4
        await choose(pilot, "Keyboard")
        await settle(pilot, fits)


async def test_duration_that_vanishes_while_the_song_changes(db, songs):  # noqa: F811
    """mpv changes the duration on its own thread, so it can be gone the next time it is read."""

    class Changing(FakePlayer):
        known = False

        @property
        def duration(self):
            self.known = not self.known
            return 100.0 if self.known else None

        @duration.setter
        def duration(self, value):
            pass

    _, (a, _, _) = songs
    db.set_duration(a, None)
    app = HumApp(db, player_factory=Changing, scanner_factory=fake_scanner)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("enter")
        app.player.position = 95.0
        for known in (False, True) * 2:
            app.player.known = known
            app._prepare_next()
            app.player.known = known
            app.main.tick()
        assert db.track(a).duration == 100.0
        assert app.player.prepared
    app.downloader.stop()
    app.scanner.stop()


@pytest.mark.parametrize("message", [HumApp.TrackChanged(1), JobDone(None, None, None)])
async def test_message_that_arrives_while_the_app_closes(app, songs, monkeypatch, message):  # noqa: F811
    remove = app._prune

    async def remove_and_report(*nodes, **options):
        await remove(*nodes, **options)
        if nodes == (app.main,):
            app.post_message(message)
            await asyncio.sleep(0.05)

    monkeypatch.setattr(app, "_prune", remove_and_report)
    async with app.run_test() as pilot:
        await pilot.pause()
