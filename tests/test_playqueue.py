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
