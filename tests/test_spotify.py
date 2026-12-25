import json

import pytest

from hum import spotify, youtube
from hum.links import Kind, parse
from hum.spotify import Song
from hum.youtube import DownloadFailed, Video


def page(entity):
    data = {"props": {"pageProps": {"state": {"data": {"entity": entity}}}}}
    return f'<html><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></html>'


def test_parse():
    rows = [
        {"title": "One", "subtitle": "A,\u00a0B", "duration": 61500},
        {"title": "Two", "subtitle": "C", "duration": 0},
        {"title": ""},
    ]
    assert spotify.parse(page({"name": "Summer", "trackList": rows})) == (
        "Summer",
        [Song("One", "A, B", 61.5), Song("Two", "C")],
    )


@pytest.mark.parametrize("text", ["", "<html></html>", page({}), page(None)])
def test_page_without_songs(text):
    with pytest.raises(DownloadFailed, match="private"):
        spotify.parse(text)


@pytest.mark.parametrize(
    "text, value",
    [
        ("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=1", "playlist/37i9dQZF1DXcBWIGoYBM5M"),
        ("open.spotify.com/intl-tr/album/4aawyAB9vmqN3uQ7FjRGTy", "album/4aawyAB9vmqN3uQ7FjRGTy"),
        ("spotify:playlist:37i9", "playlist/37i9"),
    ],
)
def test_links(text, value):
    query = parse(text)
    assert (query.kind, query.value) == (Kind.SPOTIFY, value)


def test_link_to_an_artist():
    assert parse("https://open.spotify.com/artist/abc").kind is Kind.UNSUPPORTED


SONG = Song("Midnight City", "M83", 244)


def video(title, channel="M83", duration=244.0, **options):
    return Video(title[:11].ljust(11, "x"), title, channel, duration, **options)


def test_the_right_recording_is_chosen():
    right = video("Midnight City", "M83 - Topic")
    videos = [
        video("M83 - Midnight City (Live at KEXP)", duration=250),
        video("Midnight City - M83 (cover)", "Someone"),
        video("M83 'Midnight City' Official video", duration=246),
        right,
    ]
    best = spotify.match(SONG, videos)
    assert best.id == right.id and (best.title, best.artist) == ("Midnight City", "M83")


@pytest.mark.parametrize(
    "other",
    [
        video("M83 - Wait"),
        video("Midnight City", "Unrelated"),
        video("M83 - Midnight City (10 hours)", duration=36000),
        video("M83 - Midnight City", live=True),
    ],
)
def test_something_else_is_not_taken(other):
    assert spotify.match(SONG, [other]) is None
    assert spotify.match(SONG, []) is None


def test_names_written_differently():
    song = Song("Şımarık - 2010 Remaster", "Tarkan, Guest", 235)
    assert spotify.match(song, [video("TARKAN - Simarik", "Tarkan", 238)])
    song = Song("Shake It Off (feat. X)", "Taylor Swift", 219)
    assert spotify.match(song, [video("Shake It Off", "TaylorSwiftVEVO", 242)])
    live = Song("Song - Live", "M83", 200)
    assert spotify.score(live, video("Song (Live)", duration=200)) > 3


def test_find_keeps_the_order(monkeypatch):
    songs = [Song(f"Title{n}", "Artist", 100) for n in range(12)]

    def search(text):
        number = text.removeprefix("Artist Title")
        if number == "3":
            return iter([])
        if number == "5":
            raise OSError("reset")
        return iter([Video(f"video{number:0>6}", f"Artist - Title{number}", "Artist", 100)])

    monkeypatch.setattr(youtube, "search", search)
    steps = []
    videos, missing = spotify.find(songs, steps.append, lambda: False)
    assert [video.title for video in videos] == [song.title for song in songs if song.title not in ("Title3", "Title5")]
    assert [song.title for song in missing] == ["Title3", "Title5"]
    assert max(steps) == 11


def test_find_without_a_connection(monkeypatch):
    calls = []

    def search(text):
        calls.append(text)
        raise OSError("no connection")

    monkeypatch.setattr(youtube, "search", search)
    with pytest.raises(OSError):
        spotify.find([Song(str(n), "A") for n in range(100)], lambda done: None, lambda: False)
    assert len(calls) < 10  # gives up early


def test_cancelled_find_stops(monkeypatch):
    monkeypatch.setattr(youtube, "search", lambda text: pytest.fail("not wanted any more"))
    assert spotify.find([SONG], lambda done: None, lambda: True) == ([], [SONG])
