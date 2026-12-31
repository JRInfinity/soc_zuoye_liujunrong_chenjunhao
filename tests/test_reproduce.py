"""Small deterministic checks for the reproduction pipeline. Does not launch gem5."""
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "reproduce"))
import build
import score
import run
sys.path.pop(0)


class Reproduction(unittest.TestCase):
    def test_plan(self):
        jobs = run.plan()
        with (ROOT/"results/summary.csv").open() as f:
            names = {r["case"] for r in csv.DictReader(f)}
        self.assertEqual(set(jobs), names)
        self.assertEqual(len(run.select(jobs, "smoke")), 6)
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp)
            build.make_matrices(work)
            for name, template in jobs.items():
                cmd = run.command(work, work/name, template)
                self.assertIn(str(work/"gem5"/build.OPT), cmd)
                self.assertTrue(Path(cmd[2]).is_file())
                self.assertNotIn("@", "".join(cmd))
                self.assertNotIn(str(ROOT/"results"), "".join(cmd))

    def test_paired_integer_boundary(self):
        base = dict(case="x-U", mapping={}, windows=[[100]*4 for _ in range(400)])
        test = dict(case="x-F40", mapping={}, windows=[[100]*4 for _ in range(400)],
                    grants=[5, 5], tiles=[1, 2], isp=0, display=0)
        for i in range(40):
            test["windows"][i] = [89, 89, 90, 100]
        row, masks = score.grade(test, base)
        self.assertEqual((row["low"], row["by_cpu"], row["pass40"]), (40, "40|40|0|0", 1))
        self.assertEqual(masks[0], 3)
        self.assertEqual(set(row), {"case", *score.COLUMNS})
        self.assertEqual(row["pass_unlimited"], 1)
        test["windows"][40] = [100, 100, 100, 89]
        restricted, _ = score.grade(test, base)
        self.assertEqual(restricted["pass40"], 0)
        self.assertEqual(restricted["pass_unlimited"], 1)
        self.assertEqual(score.grade(base | dict(grants=[0,0], tiles=[0,0], isp=0, display=0),
                                     base)[0]["pass_unlimited"], "")
        test["mapping"] = {"changed": True}
        with self.assertRaises(ValueError):
            score.grade(test, base)

    def test_read_and_check_snapshots(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            build.save(p/"run.json", dict(roi_start=score.EPOCH, roi_end=score.EPOCH+400*score.STEP,
                       mode="performance", cpu_count=4, npu_count=2, probe_rows=401))
            build.save(p/"mapping.json", {})
            build.save(p/"probe_schema.json", dict(npu=["new", "complete_lifetime"],
                                                   stream=["overflow", "underflow", "raster"]))
            with (p/"probe.jsonl").open("w") as stream:
                for k in range(401):
                    snapshot = dict(tick=score.EPOCH+k*score.STEP,
                                    cpu=[[200*k, 100000*k]]*4,
                                    npu=[[50+k, 21+k], [90+2*k, 35+2*k]],
                                    stream=[[5, 6, k*3240//400]]*2)
                    print(json.dumps(snapshot), file=stream)
            r = score.extract(p, "x-75-F40")
            self.assertEqual(r["windows"][0], [200]*4)
            self.assertEqual((r["tiles"], r["grants"], r["isp"]), ([400,800], [400,800], 0))
            with (p/"probe.jsonl").open("a") as stream:
                print(json.dumps(snapshot), file=stream)
            with self.assertRaises(ValueError):
                score.extract(p, "x-75-F40")

    def test_summary_export_and_strict_comparison(self):
        from contextlib import redirect_stdout
        import io
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            expected = folder/"published"
            expected.mkdir()
            records = []
            for role in score.ROLES:
                baseline = role == "U"
                records.append(dict(case="pair-"+role, mapping={}, windows=[[100]*4]*400,
                                    tiles=[0,0] if baseline else [1,2],
                                    grants=[0,0] if baseline else [20,40], isp=0, display=0,
                                    widths=[0]*400 if role=="Multi12" else [], markers={}))
            with redirect_stdout(io.StringIO()):
                score.summarize(records, folder)
            rows = score.read_csv(folder/"summary.csv")
            with (ROOT/"results/summary.csv").open() as stream:
                headers = csv.DictReader(stream).fieldnames
            self.assertTrue(set(rows[0]).issubset(headers))
            self.assertEqual([row["pass_unlimited"] for row in rows], [""]+["1"]*5)
            score.write_csv(expected/"summary.csv", rows)
            score.write_csv(expected/"widths.csv", score.read_csv(folder/"widths.csv"))
            cases = {r["case"] for r in rows}
            with redirect_stdout(io.StringIO()):
                score.compare(folder, expected, cases)
            for row in rows:
                row["passunlimited"] = row.pop("pass_unlimited")
            score.write_csv(folder/"summary.csv", rows)
            with self.assertRaises(ValueError):
                score.compare(folder, expected, cases)
            self.assertEqual(len(score.read_csv(folder/"differences.csv")), 6)

    def test_reference_is_a_separate_check(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            with self.assertRaises(ValueError):
                score.compare(out, ROOT / "results", set(run.select(run.plan(), "smoke")))
            self.assertTrue((out/"differences.csv").exists())
