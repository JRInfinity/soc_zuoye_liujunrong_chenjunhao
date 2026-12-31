#!/usr/bin/env python3
"""Boundary and multi-CPU checks for the independent 5.7D formula."""

from fractions import Fraction
import unittest

import audit57d  # Establish the read-only 5.7C audit-module path.
from width_audit import decision, mask_at


class DecisionCases(unittest.TestCase):
    def test_no_observations_and_equality(self):
        empty = [[] for _ in range(4)]
        recent = [[0, 0, 1] for _ in range(4)]
        self.assertEqual((0, 0, 0, 20), decision("zero20", empty, recent, 20))
        empty[0] = [Fraction(17, 20), Fraction(3, 20)]
        self.assertEqual((0, 0, 0, 0), decision("zero20", empty, recent, 20))

    def test_multi_cpu_match_and_density(self):
        ratios = [[Fraction(1), Fraction(0)], [], [Fraction(0), Fraction(43, 50)], []]
        quiet = [0, 0, 1]
        dense_l1 = [256, 1536, 1]
        missing = [0, 0, 0]
        self.assertEqual((5, 1, 4, 20), decision("zero20", ratios, [quiet, missing, dense_l1, missing], 0))
        self.assertEqual((5, 1, 4, 12), decision("zero12", ratios, [quiet, missing, dense_l1, missing], 0))
        self.assertEqual((5, 1, 4, 16), decision("p1640", ratios, [quiet, missing, dense_l1, missing], 0))

    def test_executed_zero_is_not_missing_or_legacy_relax(self):
        ratios = [[Fraction(1), Fraction(0)], [], [], []]
        missing = [0, 0, 0]
        trailing = [missing, missing, missing]
        cases = [([0, 0, 1], 0), ([0, 0, 0], 4), ([0, 1, 1], 4), ([1, 0, 1], 4),
                 ([32, 32, 2000], 4), ([1023, 1000, 50000], 4), ([1024, 0, 1], 12)]
        for recent, width in cases:
            self.assertEqual(decision("zero12", ratios, [recent, *trailing], 0)[3], width)

    def test_mask_direct_handoff(self):
        self.assertEqual([1, 1, 1, 1, 2, 2, 1],
                         [mask_at(20, tested) for tested in [0, 4, 8, 16, 20, 36, 40]])
        self.assertEqual([1, 1, 1, 0, 2, 0, 1],
                         [mask_at(16, tested) for tested in [0, 4, 8, 16, 20, 36, 40]])
        self.assertEqual([0, 0, 0], [mask_at(0, tested) for tested in [0, 16, 20]])


if __name__ == "__main__":
    unittest.main()

