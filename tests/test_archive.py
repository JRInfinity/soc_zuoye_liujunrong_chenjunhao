"""Compare the standalone model with the archived experiment definitions."""
import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENTS = ROOT / "experiments" / "gem5"


def definitions(p):
    tree = ast.parse(p.read_text(encoding="utf-8-sig"))
    return {node.name: ast.dump(node) for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.ClassDef))}


class TestArchive(unittest.TestCase):
    def test_multi12_controller(self):
        original = definitions(EXPERIMENTS / "5.7E/activity_control_e.py")
        self.assertIn("choose", original)
        self.assertIn("Observer", original)
        self.assertEqual(original, definitions(ROOT / "model/activity_control_e.py"))

    def test_gate_rotation_and_cut_times(self):
        model = definitions(ROOT / "model/slots.py")
        for filename in ("5.7E/activity_driver_e.py", "5.7F/activity_driver_f.py"):
            original = definitions(EXPERIMENTS / filename)
            for name in ("mask_at", "cut_times"):
                with self.subTest(filename=filename, function=name):
                    self.assertEqual(model[name], original[name])


    def test_bank_scoring(self):
        original = definitions(EXPERIMENTS / "5.4C/bank_control.py")
        standalone = definitions(ROOT / "model/bank_control.py")
        for name in ("vector", "delta", "score"):
            with self.subTest(function=name):
                self.assertEqual(standalone[name], original[name])

    def test_original_controller_cases(self):
        """Run the original branch and time boundary tests without starting gem5."""
        from tempfile import TemporaryDirectory
        import shutil
        import subprocess
        import sys

        with TemporaryDirectory() as tmp:
            for src, dst in (
                (EXPERIMENTS / "5.7E/unitE.py", "unitE.py"),
                (EXPERIMENTS / "5.7E/activity_control_e.py", "activity_control_e.py"),
                (EXPERIMENTS / "5.7E/activity_driver_e.py", "activity_driver_e.py"),
                (EXPERIMENTS / "4.3A/probe_driver.py", "probe_reference.py"),
                (ROOT / "model/bank_control.py", "bank_control.py"),
            ):
                shutil.copyfile(src, Path(tmp) / dst)
            run = subprocess.run([sys.executable, "-B", "unitE.py"], cwd=tmp,
                                 text=True, capture_output=True, timeout=20)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("PASS distinct cores", run.stdout)
