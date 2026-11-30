from pytest import raises
from pumpbot.slot_ordering_barrier import SlotOrderingBarrier


def test_barrier_blocks_later_slot_until_gap_discovery():
    gate = SlotOrderingBarrier()
    gate.add_slot(12)
    gate.begin_range(10, 11)
    assert gate.pop_next() is None
    gate.finish_range(10, 11, [10, 11])
    assert [gate.pop_next(), gate.pop_next(), gate.pop_next()] == [10, 11, 12]


def test_barrier_fail_closed_and_recovery():
    gate = SlotOrderingBarrier()
    gate.add_slot(20)
    gate.begin_range(17, 19)
    gate.fail_range(17, 19)
    assert gate.pop_next() is None
    gate.finish_range(17, 19, [17, 18, 19])
    assert gate.safe
    assert gate.pop_next() == 17


def test_barrier_rejects_invalid_slots_and_capacity():
    gate = SlotOrderingBarrier(max_buffer=1)
    gate.add_slot(5)
    with raises(OverflowError):
        gate.add_slot(6)
    with raises(ValueError):
        gate.begin_range(0, 1)
    with raises(ValueError):
        gate.begin_range(8, 7)
    gate.begin_range(1, 2)
    with raises(ValueError):
        gate.finish_range(1, 2, [3])
