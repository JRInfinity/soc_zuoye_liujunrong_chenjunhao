"""Check the frozen boundaries without starting gem5 or writing an attempt."""

from activity_audit import action, applied_mask


def run():
    modes = ("p840", "p1240", "relax40", "boost40", "joint40")
    matched = 1
    zero = [(0, 0, 1000)] * 4
    for mode, width in zip(modes, (8, 12, 0, 4, 0), strict=True):
        assert action(mode, matched, zero, True, 4) == (1, 0, width)
        assert action(mode, 0, zero, False, 12) == (0, 0, 12)
        assert action(mode, 0, zero, True, 12) == (0, 0, 0)
    for sample, (quiet, dense) in (
        ((31, 32, 100_000), (0, 0)),
        ((32, 32, 1340), (1, 0)),
        ((36, 32, 1500), (1, 0)),
        ((36, 32, 1499), (0, 0)),
        ((799, 1023, 100_000), (1, 0)),
        ((800, 1023, 100_000), (0, 0)),
        ((799, 1024, 100_000), (0, 0)),
        ((255, 1536, 100_000), (0, 0)),
        ((256, 1535, 100_000), (0, 0)),
        ((256, 1536, 100_000), (0, 1)),
        ((1023, 0, 100_000), (0, 0)),
        ((1024, 0, 100_000), (0, 1)),
        ((0, 0, 0), (0, 0)),
        ((1024, 2048, 0), (0, 0)),
    ):
        dense_or_quiet = 12 if dense else 0 if quiet else 4
        assert action("joint40", matched, [sample] + zero[1:], True, 8) == (quiet, dense, dense_or_quiet)
    assert action("joint40", 3, [(0, 0, 10), (800, 100, 100_000)] + zero[2:], True, 12) == (1, 0, 4)
    assert action("joint40", 3, [(0, 0, 10), (1024, 0, 100_000)] + zero[2:], True, 0) == (1, 2, 12)
    assert action("joint40", 1, [(0, 0, 10), (1024, 0, 100_000)] + zero[2:], True, 0) == (1, 0, 0)
    for width in (0, 4, 8, 12):
        masks = [applied_mask(width, t) for t in range(40)]
        assert masks.count(1) == masks.count(2) == width
        assert masks.count(0) == 40 - 2 * width
        assert masks[width] == masks[20 + width] == 0
    print("activity rule boundary checks pass")


if __name__ == "__main__":
    run()
