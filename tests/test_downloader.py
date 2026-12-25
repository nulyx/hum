import threading
import time

import pytest

from hum.db import ERROR, QUEUED, READY, Database
from hum.downloader import WORKERS, Downloader
from hum.youtube import Cancelled, Video, explain

ONE = Video("aaaaaaaaaaa", "Tarkan - Kuzu Kuzu (Official Video)", "netd müzik", 234)


def wait_until(condition, timeout=5):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


def fake_fetch(video_id, folder, audio_format, on_info, on_progress, cancelled):
    on_info(Video(video_id, f"Artist - Song {video_id[0]} [4K]", "Channel", 100))
    on_progress(0.5)
    path = folder / f"{video_id}.{'mp3' if audio_format == 'mp3' else 'opus'}"
    path.write_bytes(b"audio")
    return path


@pytest.fixture
def make(db, tmp_path):
    created = []

    def factory(fetch=fake_fetch, start=True):
        downloader = Downloader(db, tmp_path / "work", lambda track_id: None, fetch)
        created.append(downloader)
        if start:
            downloader.start()
        return downloader

    yield factory
    for downloader in created:
        downloader.stop()


def test_download_ends_in_target_folder(db, make, tmp_path):
    mix = db.create_playlist("Mix")
    downloader = make()
    assert downloader.add([ONE], mix, tmp_path / "music") == (1, 0)
    wait_until(lambda: not downloader.progress())
    (track,) = db.tracks(mix)
    assert track.status == READY
    assert track.path == str(tmp_path / "music" / "Artist - Song a.opus")
    assert (tmp_path / "music" / "Artist - Song a.opus").read_bytes() == b"audio"
    assert list((tmp_path / "work").iterdir()) == []


def test_title_is_clean_before_download_starts(db, make, tmp_path):
    make(start=False).add([ONE, Video("bbbbbbbbbbb")], None, tmp_path)
    assert [(t.title, t.artist) for t in db.tracks()] == [("Kuzu Kuzu", "Tarkan"), ("youtu.be/bbbbbbbbbbb", "")]


def test_same_video_is_not_downloaded_twice(db, make, tmp_path):
    rock, pop = db.create_playlist("Rock"), db.create_playlist("Pop")
    downloader = make()
    downloader.add([ONE], rock, tmp_path)
    assert downloader.add([ONE], pop, tmp_path) == (0, 1)
    wait_until(lambda: not downloader.progress())
    assert downloader.add([ONE], pop, tmp_path) == (0, 1)
    assert len(db.tracks()) == len(db.tracks(rock)) == len(db.tracks(pop)) == 1


def test_missing_file_is_downloaded_again(db, make, tmp_path):
    downloader = make()
    downloader.add([ONE], None, tmp_path)
    wait_until(lambda: not downloader.progress())
    (tmp_path / "Artist - Song a.opus").unlink()
    assert downloader.add([ONE], None, tmp_path) == (1, 0)
    wait_until(lambda: not downloader.progress())
    assert (tmp_path / "Artist - Song a.opus").exists()


def test_at_most_three_at_once(make, tmp_path):
    running, most = 0, 0
    lock, gate = threading.Lock(), threading.Event()

    def fetch(video_id, folder, *rest):
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
        gate.wait(5)
        with lock:
            running -= 1
        return fake_fetch(video_id, folder, *rest)

    downloader = make(fetch)
    downloader.add([Video(letter * 11, letter) for letter in "abcdefg"], None, tmp_path)
    wait_until(lambda: running == WORKERS)
    time.sleep(0.05)
    assert most == WORKERS == 3
    assert sum(value is None for value in downloader.progress().values()) == 4  # waiting
    gate.set()
    wait_until(lambda: not downloader.progress())
    assert len(list(tmp_path.glob("*.opus"))) == 7


def test_error_and_retry(db, make, tmp_path):
    fail = True

    def fetch(*args):
        if fail:
            raise RuntimeError("ERROR: [youtube] aaaaaaaaaaa: Private video. Sign in if you've been granted access")
        return fake_fetch(*args)

    downloader = make(fetch)
    downloader.add([ONE], None, tmp_path)
    wait_until(lambda: not downloader.progress())
    (track,) = db.tracks()
    assert (track.status, track.error) == (ERROR, "The video is private.")
    fail = False
    downloader.retry(track.id)
    wait_until(lambda: not downloader.progress())
    assert db.track(track.id).status == READY


def test_cancelled_download_leaves_nothing(db, make, tmp_path):
    started = threading.Event()

    def fetch(video_id, folder, audio_format, on_info, on_progress, cancelled):
        (folder / "half.part").write_bytes(b"x")
        started.set()
        wait_until(cancelled)
        raise Cancelled

    downloader = make(fetch)
    downloader.add([ONE], None, tmp_path / "music")
    started.wait(5)
    track_id = db.tracks()[0].id
    downloader.cancel(track_id)
    db.delete_track(track_id)
    wait_until(lambda: list((tmp_path / "work").iterdir()) == [])
    assert not (tmp_path / "music").exists()


def test_adding_a_cancelled_video_again_at_once(db, make, tmp_path):
    """The first download notices late that it was cancelled, and must not remove the files of the second."""
    started, go_on, calls = threading.Event(), threading.Event(), []

    def fetch(video_id, folder, *args):
        calls.append(video_id)
        if len(calls) == 1:
            started.set()
            go_on.wait(5)
            raise Cancelled
        return fake_fetch(video_id, folder, *args)

    downloader = make(fetch)
    downloader.add([ONE], None, tmp_path)
    started.wait(5)
    track_id = db.tracks()[0].id
    downloader.cancel(track_id)
    db.delete_track(track_id)
    downloader.add([ONE], None, tmp_path)
    time.sleep(0.15)
    assert len(calls) == 1  # waits for the folder
    go_on.set()
    wait_until(lambda: not downloader.progress())
    assert db.tracks()[0].status == READY
    assert list((tmp_path / "work").iterdir()) == []


def test_two_running_copies_share_the_downloads(db, make, tmp_path):
    calls = []

    def slow(video_id, *args):
        calls.append(video_id)
        time.sleep(0.05)
        return fake_fetch(video_id, *args)

    videos = [Video(letter * 11, f"Song {letter}", "Artist") for letter in "abcdef"]
    first = make(slow, start=False)
    first.add(videos, None, tmp_path / "music")
    other_db = Database(tmp_path / "hum.db")
    second = Downloader(other_db, tmp_path / "work", lambda track_id: None, slow)
    first.start()
    second.start()
    wait_until(lambda: not first.progress() and not second.progress())
    second.stop()
    other_db.close()
    assert sorted(calls) == [video.id for video in videos]
    assert {track.status for track in db.tracks()} == {READY}
    assert len(list((tmp_path / "music").iterdir())) == 6
    assert list((tmp_path / "work").iterdir()) == []


def test_unfinished_downloads_resume_on_next_start(db, make, tmp_path):
    started = threading.Event()

    def stuck(video_id, folder, audio_format, on_info, on_progress, cancelled):
        started.set()
        wait_until(cancelled)
        raise Cancelled

    first = make(stuck)
    first.add([ONE], None, tmp_path)
    started.wait(5)
    first.stop()
    assert db.tracks()[0].status == QUEUED

    second = make()
    wait_until(lambda: not second.progress())
    assert db.tracks()[0].status == READY


def test_same_name_gets_a_number(db, make, tmp_path):
    def fetch(video_id, folder, audio_format, on_info, on_progress, cancelled):
        on_info(Video(video_id, "Same Name", "Channel"))
        path = folder / "x.m4a"
        path.write_bytes(b"x")
        return path

    downloader = make(fetch)
    downloader.add([Video(letter * 11, letter) for letter in "abc"], None, tmp_path)
    wait_until(lambda: not downloader.progress())
    assert sorted(p.name for p in tmp_path.glob("*.m4a")) == [
        "Channel - Same Name (2).m4a", "Channel - Same Name (3).m4a", "Channel - Same Name.m4a",
    ]  # fmt: skip


def test_mp3_setting(db, make, tmp_path):
    db.set("audio_format", "mp3")
    downloader = make()
    downloader.add([ONE], None, tmp_path)
    wait_until(lambda: not downloader.progress())
    assert db.tracks()[0].path.endswith(".mp3")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ERROR: [youtube] x: Video unavailable. This video has been removed by the uploader", "was removed"),
        (
            "ERROR: [youtube] x: Sign in to confirm your age. This video may be inappropriate for some users.",
            "age-restricted",
        ),
        ("ERROR: [youtube] x: Sign in to confirm you’re not a bot.", "temporarily blocking"),
        ("<urlopen error [Errno -3] Temporary failure in name resolution>", "No internet"),
        ("ERROR: unable to download video data: HTTP Error 403: Forbidden", "try updating"),
        ("The read operation timed out", "timed out"),
        ("ERROR: [youtube] aaaaaaaaaaa: Something odd; please report this issue", "Unexpected error: Something odd"),
    ],
)
def test_errors_are_explained(raw, expected):
    assert expected in explain(RuntimeError(raw))


def test_unwritable_folder_is_explained():
    assert explain(PermissionError(13, "Permission denied", "/root")) == "Cannot write to the folder: /root"
