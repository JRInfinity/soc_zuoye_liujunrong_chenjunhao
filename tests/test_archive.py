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
        import subprocess
        import sys

        final = ROOT / "simulation/project/5.7F"
        run = subprocess.run([sys.executable, "-B", "unitE.py"], cwd=final,
                             text=True, capture_output=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("PASS distinct cores", run.stdout)

    def test_final_configuration(self):
        final = ROOT / "simulation/project/5.7F"
        source = (final / "system_activity_e_f.py").read_text(encoding="utf-8")
        self.assertIn("from activity_driver_f import ActivityDriver", source)
        for module, names in (("bank_control", ("vector", "delta", "score", "transition")),
                              ("activity_control_e", ("Observer", "choose")),
                              ("slots", ("mask_at", "cut_times"))):
            filename = "activity_driver_f" if module == "slots" else module
            original = definitions(final / (filename + ".py"))
            local = definitions(ROOT / "model" / (module + ".py"))
            for name in names:
                self.assertEqual(original[name], local[name], name)

    def test_hardware_mirror(self):
        board = ROOT / "simulation/hardware/soc_final_npu"
        devices = ROOT / "gem5/soc_final_npu"
        expected = {p.name: p.read_bytes() for p in board.iterdir() if p.is_file()}
        self.assertEqual(len(expected), 9)
        self.assertEqual(expected, {p.name: p.read_bytes() for p in devices.iterdir() if p.is_file()})

    def test_firmware_sources(self):
        # Execute only the generator definitions. No assembler or gem5 invocation.
        import runpy

        folder = ROOT / "simulation/project/5.7F/firmwareF"
        script = runpy.run_path(str(folder / "build.py"), run_name="generator")
        source = script["SOURCE"].read_text(encoding="utf-8")
        head = source[:source.index("    li s9, 37")]
        tail = source[source.index("    .section .bss"):]
        variants = {"K" + str(n): ("k", script["chase"](n)) for n in (20, 44, 56)}
        variants.update({"L36": ("l", script["chase"](36)), "V5": ("k", script["stream"]())})
        for period, first in ((275, 135), (725, 315)):
            variants["T" + str(period)] = ("l", script["dynamic"](period, first))
        for name, (seed, body) in variants.items():
            expected = head.replace("0x69da093c113d3b61", hex(script["SEEDS"][seed])) + body + tail
            self.assertEqual(expected, (folder / (name + ".S")).read_text(encoding="utf-8"), name)
