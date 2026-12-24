import pytest

from ragent_agent.ids import Snowflake


def test_sequence_rolls_over_to_next_millisecond():
    ticks = iter([1000] * 4097 + [1001] * 3)
    ids = Snowflake(3, 7, clock=lambda: 1288834974657 + next(ticks))
    values = [int(ids.next_id()) for _ in range(4097)]
    assert values == sorted(set(values))
    assert values[-1] >> 22 == 1001
    assert (values[0] >> 17 & 31, values[0] >> 12 & 31) == (7, 3)


def test_small_clock_rollback_keeps_order_and_large_one_fails():
    now = [1288834974657 + 10_000]
    ids = Snowflake(0, 0, clock=lambda: now[0])
    first = int(ids.next_id())
    now[0] -= 1500
    assert int(ids.next_id()) > first
    now[0] -= 1000
    with pytest.raises(RuntimeError):
        ids.next_id()
