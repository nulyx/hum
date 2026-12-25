import io
import subprocess
import sys

import pytest
from yt_dlp.networking import Response
from yt_dlp.networking.exceptions import HTTPError

from hum import youtube


class FakeClient:
    """Stands in for YoutubeDL; answers the stream address with the given status codes, the last one forever."""

    def __init__(self, *codes):
        self.codes = list(codes)
        self.requests = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def extract_info(self, url, download):
        return {"url": "https://stream/a", "http_headers": {"User-Agent": "x"}}

    def urlopen(self, request):
        self.requests.append(request)
        code = self.codes.pop(0) if len(self.codes) > 1 else self.codes[0]
        response = Response(io.BytesIO(), request.url, {}, status=code)
        if code >= 400:
            raise HTTPError(response)
        return response


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(youtube.time, "sleep", lambda seconds: None)

    def use(*codes):
        fake = FakeClient(*codes)
        monkeypatch.setattr(youtube, "_client", lambda **options: fake)
        return fake

    return use


def test_stream_waits_until_the_address_opens(client):
    fake = client(403, 403, 206)
    assert youtube.stream("a" * 11) == ("https://stream/a", {"User-Agent": "x"})
    assert len(fake.requests) == 3
    assert fake.requests[0].headers["User-Agent"] == "x"


def test_stream_that_never_opens(client, monkeypatch):
    client(403)
    monkeypatch.setattr(youtube, "OPEN_SECONDS", 0.01)
    with pytest.raises(youtube.DownloadFailed, match="Try again"):
        youtube.stream("a" * 11)


def test_stream_that_is_gone_is_not_retried(client):
    fake = client(404)
    with pytest.raises(youtube.DownloadFailed):
        youtube.stream("a" * 11)
    assert len(fake.requests) == 1


def test_loading_from_several_threads_at_once():
    code = """
import threading
from hum import youtube
errors = []
start = threading.Barrier(8)
def load():
    start.wait()
    try:
        youtube._client().close()
        youtube._load().networking.exceptions.HTTPError
    except Exception as error:
        errors.append(error)
threads = [threading.Thread(target=load) for _ in range(8)]
[thread.start() for thread in threads]
[thread.join() for thread in threads]
assert not errors, errors
"""
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)


def test_search_for_playlists(monkeypatch):
    entries = [
        {"id": "PL1", "title": "One", "channel": "Someone"},
        {"id": "PL1", "title": "One"},  # repeated
        {"id": "RDabc", "title": "Mix - endless"},
        {"id": "RDCLAK5uy_x", "title": "Made by YouTube Music", "playlist_count": 50},
        {"id": "PL2", "title": None},
        None,
    ]

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def extract_info(self, url, download, process):
            assert url == "https://www.youtube.com/results?search_query=a+%26+b&sp=EgIQAw%3D%3D"
            return {"entries": iter(entries)}

    monkeypatch.setattr(youtube, "_client", lambda **options: Client())
    assert list(youtube.search_playlists("a & b")) == [
        youtube.PlaylistInfo("PL1", "One", "Someone"),
        youtube.PlaylistInfo("RDCLAK5uy_x", "Made by YouTube Music", "", 50),
    ]
