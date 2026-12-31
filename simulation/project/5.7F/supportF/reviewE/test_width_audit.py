#!/usr/bin/env python3
"""Boundary and multi-CPU checks for the independent 5.7E formula."""

from fractions import Fraction
import unittest

import audit57e  # Establish the read-only 5.7C audit-module path.
from width_audit import decision, mask_at


class DecisionCases(unittest.TestCase):
    def test_no_observations_and_equality(self):
        empty = [[] for _ in range(4)]
        recent = [[0, 0, 1] for _ in range(4)]
        self.assertEqual((0, 0, 0, 0, 20), decision("multi12", empty, recent, 20))
        empty[0] = [Fraction(17, 20), Fraction(3, 20)]
        self.assertEqual((0, 0, 0, 0, 0), decision("multi12", empty, recent, 20))

    def test_multi_cpu_match_and_density(self):
        ratios = [[Fraction(1), Fraction(0)], [], [Fraction(0), Fraction(43, 50)], []]
        quiet = [0, 0, 1]
        dense_l1 = [256, 1536, 1]
        missing = [0, 0, 0]
        self.assertEqual((5, 1, 4, 0, 20), decision("multi12", ratios, [quiet, missing, dense_l1, missing], 0))
        for other in (0, 1):
            ratios[2] = [Fraction(int(j == other)) for j in range(2)]
            regular = [[8, 0, 2000], missing, [0, 12, 2000], missing]
            self.assertEqual((5, 0, 0, 5, 12), decision("multi12", ratios, regular, 0))
            self.assertEqual((5, 0, 0, 5, 4), decision("zero20", ratios, regular, 0))

    def test_each_cpu_counts_once_and_dense_takes_priority(self):
        full = [Fraction(1), Fraction(1)]
        regular = [40, 0, 2000]
        dense = [1024, 0, 10]
        missing = [0, 0, 0]
        self.assertEqual((1, 0, 0, 1, 4),
                         decision("multi12", [full, [], [], []], [regular, missing, missing, missing], 0))
        self.assertEqual((7, 0, 4, 3, 20),
                         decision("multi12", [full, full, full, []], [regular, regular, dense, missing], 0))

    def test_executed_zero_is_not_missing_or_legacy_relax(self):
        ratios = [[Fraction(1), Fraction(0)], [], [], []]
        missing = [0, 0, 0]
        trailing = [missing, missing, missing]
        cases = [([0, 0, 1], 0), ([0, 0, 0], 4), ([0, 1, 1], 4), ([1, 0, 1], 4),
                 ([32, 32, 2000], 4), ([1023, 1000, 50000], 4), ([1024, 0, 1], 20),
                 ([255, 1536, 1], 4), ([256, 1535, 1], 4), ([256, 1536, 1], 20)]
        for recent, width in cases:
            self.assertEqual(decision("multi12", ratios, [recent, *trailing], 0)[-1], width)

    def test_mask_direct_handoff(self):
        self.assertEqual([1, 1, 1, 1, 2, 2, 1],
                         [mask_at(20, tested) for tested in [0, 4, 8, 16, 20, 36, 40]])
        self.assertEqual([1, 1, 1, 0, 2, 0, 1],
                         [mask_at(16, tested) for tested in [0, 4, 8, 16, 20, 36, 40]])
        self.assertEqual([1, 1, 0, 0, 0, 2, 2, 0, 2],
                         [mask_at(12, tested) for tested in [0, 8, 12, 16, 19, 20, 28, 32, 100]])
        self.assertEqual([0, 0, 0], [mask_at(0, tested) for tested in [0, 16, 20]])


if __name__ == "__main__":
    unittest.main()

