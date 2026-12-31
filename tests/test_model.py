import unittest
from dataclasses import replace
from fractions import Fraction
from unittest.mock import Mock

from demo import example, run
from model.activity_control_e import choose
from model.bank_control import NAMES, score, vector
from model.drive import drive
from model.runner import Controller, grant
from model.slots import mask_at
from verify_results import audit, passes


def width(recent, p=Fraction(1), prev=4):
    rs = [[str(p), "0"] for _ in recent] if p is not None else [[] for _ in recent]
    return choose("multi12", p, rs + [[]] * (4 - len(rs)),
                  recent + [(0, 0, 0)] * (4 - len(recent)), prev)["width"]


class TestFeedback(unittest.TestCase):
    def test_overlap_and_minimum_samples(self):
        raw = [(0, 0, 0, 0, 34), (0, 0, 0, 1, 6), (0, 1, 0, 0, 600),
               (4, 0, 0, 0, 16), (4, 1, 0, 0, 16), (5, 0, 1, 7, 31)]
        v = vector(raw, NAMES)
        self.assertEqual((sum(v[0]), v[4][0], v[5][15]), (40, 32, 31))
        args = [[(0, 0)] * 4, [(1, 1)] * 4]
        self.assertIsNone(score(v, *args)[0])
        v[5][15] += 1
        self.assertEqual(score(v, *args)[0], Fraction(17, 20))

    def test_strict_threshold_and_history(self):
        r = [(1024, 0, 1)]
        self.assertEqual(width(r, Fraction(17, 20)), 0)
        self.assertEqual(width(r, Fraction(851, 1000)), 20)
        self.assertEqual(width(r, None, 12), 12)

    def test_dense_priority_and_minimum_counts(self):
        self.assertEqual(width([(1023, 0, 1)]), 4)
        self.assertEqual(width([(255, 1536, 1)]), 4)
        self.assertEqual(width([(256, 1535, 1)]), 4)
        self.assertEqual(width([(256, 1536, 1)]), 20)
        self.assertEqual(width([(1, 0, 1), (0, 1, 1)]), 12)
        self.assertEqual(width([(1, 0, 1), (0, 1, 1), (1024, 0, 1)]), 20)
        self.assertEqual(width([(0, 0, 1)]), 0)
        self.assertEqual(width([(0, 0, 0)]), 4)

    def test_only_matched_cores_count(self):
        result = choose("multi12", Fraction(1), [["1", "1"], ["0.85", "0"], [], []],
                        [(20, 3, 1), (1500, 2, 1), (20, 0, 1), (0, 0, 0)], 0)
        self.assertEqual((result["width"], result["matched"]), (4, 1))

    def test_rotation_and_no_reassignment(self):
        self.assertEqual([mask_at(12, t) for t in (0, 11, 12, 20, 32, 40)], [1, 1, 0, 2, 0, 1])
        self.assertIsNone(grant("npu0", 1))
        self.assertIsNone(grant("npu1", 2))
        self.assertEqual(grant("npu1", 1), "npu1")
        for src in ("isp", "display"):
            self.assertEqual(grant(src, 2), src)

    def test_sample_order(self):
        ctl = Controller()
        points = [point for _, point in example()]
        ctl.sample(points[0])
        with self.assertRaises(ValueError):
            ctl.sample(points[2])
        ctl.sample(points[1])
        with self.assertRaises(ValueError):
            ctl.sample(replace(points[0], us=200))

    def test_fixed_banks_with_program_changes(self):
        rows = run()
        self.assertEqual([r[0] for r in rows], list(range(500, 2400, 100)))
        self.assertEqual([r[3] for r in rows if r[0] in (500, 700, 1300, 1900)], [4, 12, 20, 0])
        self.assertTrue(all(video == 500 and sent + blocked == 2000
                            for *_, sent, blocked, video in rows))

    def test_event_loop(self):
        data = {p.us: p for _, p in example()}
        times = [0]
        budget = Mock()

        def read(t):
            self.assertEqual(times[-1], t)
            return data[t]

        actions = drive(times.append, read, budget, 2400)
        self.assertEqual(times, list(range(0, 2401, 4)))
        self.assertEqual([(a["t"], a["width"]) for a in actions], [(r[0], r[3]) for r in run()])
        masks = [c.args for c in budget.setProbeGate.call_args_list]
        self.assertEqual(masks[:125], [(0, False)] * 125)
        self.assertEqual(masks[125:131], [(2, False)] + [(0, False)] * 4 + [(1, False)])
        self.assertEqual(masks[-1], (0, False))


class TestResults(unittest.TestCase):
    def test_score_boundaries(self):
        base = {f"i{i}": 10 for i in range(4)}
        row = {**base, "i2": 9, "low": 40, "isp": 0, "display": 0}
        self.assertTrue(passes(row, base))
        for key, value in (("i2", 8), ("low", 41), ("display", 1), ("isp", 1)):
            self.assertFalse(passes({**row, key: value}, base))

    def test_published_counts(self):
        inputs, _, accepted, _ = audit()
        self.assertEqual([len(accepted[p]) for p in ("F40", "P40", "P12", "Zero20", "Multi12")],
                         [9, 13, 18, 19, 22])
        self.assertEqual(set(inputs) - accepted["Multi12"],
                         {"K44-H0-XL36-H0-75", "K44-H0-XL36-H0-90"})


if __name__ == "__main__":
    unittest.main()
