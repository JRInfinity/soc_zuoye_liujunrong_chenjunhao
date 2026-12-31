"""Time slicing helpers from the gem5 Multi12 experiment driver."""
WIDTHS = (0, 4, 12, 16, 20)


def mask_at(width, t):
    """Mask following the event-after boundary, using global cell parity."""
    assert width in WIDTHS and t >= 0
    return 1 << ((t // 20) % 2) if t % 20 < width else 0


def cut_times(start, finish):
    """Same observation schedule for every new mode and every chosen width."""
    assert start % 100 == finish % 100 == 0 and finish == start + 100
    return [x for t in range(start, finish, 20)
            for x in (t + 4, t + 8, t + 12, t + 16, t + 20)]
