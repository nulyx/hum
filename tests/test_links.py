import pytest

from hum.links import Kind, parse, playlist_id

ID = "dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.youtube.com/watch?v={ID}",
        f"http://youtube.com/watch?v={ID}&t=42s",
        f"https://m.youtube.com/watch?app=desktop&v={ID}",
        f"https://music.youtube.com/watch?v={ID}&si=abc",
        f"https://youtu.be/{ID}?si=xyz",
        f"youtu.be/{ID}",
        f"www.youtube.com/watch?v={ID}",
        f"HTTPS://YouTube.com/watch?v={ID}",
        f"https://www.youtube.com/shorts/{ID}",
        f"https://www.youtube.com/live/{ID}?feature=share",
        f"https://www.youtube.com/embed/{ID}",
        f"https://www.youtube.com/watch?v={ID}&list=PL12345&index=3",  # a single video from within a playlist
        f"  https://youtu.be/{ID}  ",
    ],
)
def test_video_links(url):
    query = parse(url)
    assert (query.kind, query.value) == (Kind.VIDEO, ID)


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/playlist?list=PLabc_123-X",
        "youtube.com/playlist?list=PLabc_123-X&si=1",
        "https://music.youtube.com/playlist?list=PLabc_123-X",
        "https://www.youtube.com/watch?list=PLabc_123-X",
    ],
)
def test_playlist_links(url):
    query = parse(url)
    assert (query.kind, query.value) == (Kind.PLAYLIST, "PLabc_123-X")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/@tarkan",
        "https://www.youtube.com/",
        "https://www.youtube.com/watch?v=short",
        "https://open.spotify.com/track/123",
        "https://youtube.com.example.org/watch?v=dQw4w9WgXcQ",
        "https://[broken",
    ],
)
def test_other_links_are_refused(url):
    query = parse(url)
    assert query.kind is Kind.UNSUPPORTED
    assert query.value


@pytest.mark.parametrize(
    "text",
    [
        "tarkan kuzu kuzu",
        "AC/DC",
        "Will.i.am",
        "...Baby One More Time",
        "P.S. I Love You",
        "'Heroes'",
        "what is youtube.com",
        "dQw4w9WgXcQ",
    ],
)
def test_plain_text_is_a_search(text):
    query = parse(text)
    assert (query.kind, query.value) == (Kind.SEARCH, text)


@pytest.mark.parametrize(
    ("text", "path"),
    [
        ("/musique été/a b.mp3", "/musique été/a b.mp3"),
        ("~/Musique été", "~/Musique été"),
        ("./a.mp3", "./a.mp3"),
        ("'/musique été/a b.mp3'", "/musique été/a b.mp3"),
        (r"/musique été/a\ b\ \(1\).mp3", "/musique été/a b (1).mp3"),
        (r"C:\Musique été\a.mp3", r"C:\Musique été\a.mp3"),
        (r'"C:\Musique été\a b.mp3"', r"C:\Musique été\a b.mp3"),
        (r"\\server\musique été", r"\\server\musique été"),
    ],
)
def test_paths(text, path):
    query = parse(text)
    assert (query.kind, query.value) == (Kind.PATH, path)


@pytest.mark.parametrize("name", ["a b (1).mp3", "ab.mp3"])
def test_file_address(tmp_path, name):
    query = parse((tmp_path / name).as_uri())
    assert (query.kind, query.value) == (Kind.PATH, str(tmp_path / name))


def test_empty():
    assert parse("   ").kind is Kind.EMPTY


def test_playlist_of_a_link():
    assert playlist_id("https://www.youtube.com/playlist?list=PL123") == "PL123"
    assert playlist_id(f"https://www.youtube.com/watch?v={ID}&list=PL123&index=2") == "PL123"
    assert playlist_id(f"https://youtu.be/{ID}") is None
    assert playlist_id("https://example.org/?list=PL123") is None
    assert playlist_id("PL123") is None
