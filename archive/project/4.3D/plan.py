from dataclasses import dataclass
import csv
import json
from pathlib import Path

BATCH = Path(__file__).resolve().parent
PROJECT = BATCH.parent
ROOT = Path('build-work').resolve() / BATCH.name
C43 = PROJECT / "4.3C"
A43 = PROJECT / "4.3A"
V41 = PROJECT / "4.1"
V42 = PROJECT / "4.2D"
BLIND = PROJECT / "4.2V"
B43 = PROJECT / "4.3B"
BINARY = Path((BATCH / "new_binary.txt").read_text().strip())
BINARY_SHA = "5c4da210a628f6e59dce6830a77b03c8736fd0bbf3211cead63664a98d9eb03d"
CAL_OLD = V41 / "runs/calibration/attempt-02/stats.txt"
T = 5.349676061813812
US = 1_000_000
EPOCH = 25_000 * US
INPUTS = ("D5", "D1", "cA75", "dS90")
LIVE = ("u20", "u100", "h96", "h1024", "he", "hl")
REPLAY = tuple("r" + mode for mode in LIVE)
ONLINE = LIVE + REPLAY
REGULAR = ("cpu-only",)
WIDTHS = {"u20": 20, "u100": 100}

@dataclass(frozen=True)
class Case:
    name: str
    input: str
    mode: str
    kind: str
    window_us: int = 40_000

    @property
    def seed(self):
        return self.input[0] if self.input[0] in "cd" else "original"

    @property
    def layout(self):
        return self.input[1] if self.input[0] in "cd" else "sync"

    @property
    def hz(self):
        return 90 if self.input.endswith("90") else 75

    @property
    def phase(self):
        return {"D5": 5000, "D1": 100}.get(self.input, 500)

    @property
    def reuse(self):
        return self.mode == "cpu-only" or self.mode in REPLAY and self.name in alias_map()

def alias_map():
    path = BATCH / "replay_sources.json"
    return json.loads(path.read_text()) if path.exists() else {}

def thresholds():
    with (BATCH / "thresholds.csv").open(newline="") as source:
        return {row["mode"]: int(row["threshold"]) for row in csv.DictReader(source)}

def mains():
    return [Case(f"{load}-{mode}", load, mode,
                 "baseline" if mode == "cpu-only" else "replay" if mode in REPLAY else "online")
            for load in INPUTS for mode in (*REGULAR, *LIVE, *REPLAY)]

def preflights():
    return []

def frozen(name):
    with (C43 / "attempts.csv").open(newline="") as source:
        for row in csv.DictReader(source):
            if row["case"] == name and row["accepted"] == "1":
                return C43 / row["path"]
    with (C43 / "aliases.csv").open(newline="") as source:
        for row in csv.DictReader(source):
            if row["case"] == name:
                return (C43 / row["source"]).resolve()
    raise KeyError(name)

def historical(case):
    if case.mode == "cpu-only":
        return frozen(case.name)
    return (BATCH / alias_map()[case.name]["path"]).resolve()

def arguments(case, dest):
    reference = json.loads((frozen(case.input + "-hybrid") / "launch.json").read_text())
    args = [str(BINARY), "--outdir=" + str(dest), str(BATCH / "system_online.py"), *reference["argv"][3:]]
    option = args.index("--online-mode")
    assert args[option + 1] == "hybrid"
    args[option + 1] = case.mode
    if case.mode in REPLAY:
        option = args.index("--online-calibration")
        del args[option:option + 2]
        args += ["--online-replay", str(BATCH / "schedules" / (case.name + ".json"))]
    elif case.mode in WIDTHS:
        args += ["--probe-width-us", str(WIDTHS[case.mode])]
    else:
        args += ["--probe-stop-targets", str(thresholds()[case.mode])]
    return args
