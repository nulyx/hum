import random

from hum.playqueue import PlayQueue


def drain(queue):
    result = []
    while (item := queue.next()) is not None:
        result.append(item)
    return result


def test_next_and_previous():
    queue = PlayQueue()
    queue.start([1, 2, 3], 2)
    assert queue.next() == 3
    assert queue.next() is None
    assert queue.previous() == 2
    assert queue.previous() == 1
    assert queue.previous() is None
    assert queue.next() == 2


def test_empty_queue():
    queue = PlayQueue()
    queue.repeat = "all"
    assert queue.next() is None
    assert queue.previous() is None


def test_repeat():
    queue = PlayQueue()
    queue.start([1, 2], 2)
    assert queue.cycle_repeat() == "all"
    assert queue.next() == 1
    assert queue.previous() == 2
    assert queue.cycle_repeat() == "one"
    assert queue.next(finished=True) == 2  # the same track when it ends by itself
    assert queue.next() == 1  # the n key still moves on
    assert queue.cycle_repeat() == "off"


def test_shuffle_plays_everything_once():
    random.seed(1)
    queue = PlayQueue()
    queue.start(range(10), 4)
    queue.set_shuffle(not queue.shuffle)
    rest = drain(queue)
    assert sorted(rest + [4]) == list(range(10))
    assert rest != sorted(rest)
    queue.set_shuffle(not queue.shuffle)
    assert queue.current == rest[-1]


def test_removed_current_continues_from_same_place():
    queue = PlayQueue()
    queue.start([1, 2, 3, 4], 2)
    queue.sync([1, 3, 4])
    assert queue.current == 2
    assert queue.next() == 3


def test_previous_after_current_is_removed():
    queue = PlayQueue()
    queue.start([1, 2, 3], 2)
    queue.sync([1, 3])
    assert queue.previous() == 1


def test_sync_adds_new_and_follows_reordering():
    queue = PlayQueue()
    queue.start([1, 2], 2)
    queue.sync([2, 1, 5])
    assert drain(queue) == [1, 5]

    queue.start([1, 2, 3], 1)
    queue.set_shuffle(not queue.shuffle)
    queue.sync([1, 2, 3, 4, 5])
    assert sorted(drain(queue)) == [2, 3, 4, 5]


def test_picked_tracks_play_next_and_the_order_continues():
    queue = PlayQueue()
    queue.start([1, 2, 3, 4], 1)
    assert queue.play_next(4)
    assert queue.play_next(9)  # may come from another playlist
    assert [queue.next(), queue.next(), queue.next()] == [4, 9, 2]
    queue.play_next(9)
    assert queue.next() == 9
    assert queue.previous() == 2
    assert queue.next() == 3


def test_picking_twice_takes_it_back():
    queue = PlayQueue()
    queue.start([1, 2], 1)
    assert queue.play_next(9)
    assert not queue.play_next(9)
    assert queue.next() == 2


def test_picked_track_comes_before_repeating():
    queue = PlayQueue()
    queue.start([1, 2], 1)
    queue.repeat = "one"
    queue.play_next(9)
    assert queue.next(finished=True) == 9
    assert queue.next(finished=True) == 9
    assert queue.next() == 2


def test_peek_agrees_with_next():
    random.seed(3)
    queue = PlayQueue()
    queue.start([1, 2, 3], 1)
    queue.set_shuffle(True)
    queue.repeat = "all"
    queue.play_next(9)
    for finished in [True, False] * 20:  # several rounds, each shuffled anew
        expected = queue.peek(finished)
        assert queue.peek(finished) == expected
        before = queue.current
        assert queue.next(finished) == expected != before
    queue.repeat = "one"
    assert queue.peek(finished=True) == queue.current != queue.peek()


def test_following():
    queue = PlayQueue()
    assert queue.following() == []
    queue.start([1, 2, 3, 4], 2)
    queue.play_next(9)
    assert queue.following() == [3, 4]
    queue.repeat = "all"
    assert queue.following() == [3, 4, 1, 2]
    queue.set_shuffle(True)
    expected = queue.following()
    assert len(expected) == 7
    queue.upcoming.clear()
    assert [queue.next() for _ in expected] == expected


def test_jump():
    queue = PlayQueue()
    queue.start([1, 2, 3, 4], 1)
    queue.play_next(8)
    queue.play_next(9)
    queue.jump(1, picked=True)
    assert queue.current == 9 and queue.upcoming == [8]
    queue.jump(1, picked=False)
    assert queue.current == 3 and queue.upcoming == [8]
    assert [queue.next(), queue.next(), queue.next()] == [8, 4, None]
    queue.repeat = "all"
    queue.jump(2, picked=False)  # into the next round
    assert queue.current == 3 and queue.next() == 4
