import csv
from difflib import unified_diff
import gzip
from hashlib import sha256
import json
from pathlib import Path
import shutil

BATCH=Path(__file__).resolve().parent
OLD=BATCH.parent/"4.3B"
ROOT=Path('build-work').resolve()/BATCH.name

def replace(s,a,b):
    assert s.count(a)==1,a
    return s.replace(a,b)

def install(name,changes):
    old=(OLD/name).read_text()
    out=old
    for a,b in changes:
        out=replace(out,a,b)
    (BATCH/name).write_text(out,newline="\n")
    return "".join(unified_diff(old.splitlines(True),out.splitlines(True),f"a/{name}",f"b/{name}"))

def sha(p):
    with p.open("rb") as f:
        return sha256_file(f)

def sha256_file(f):
    h=sha256()
    while data:=f.read(4*1024*1024):
        h.update(data)
    return h.hexdigest()

def main():
    ROOT.mkdir(exist_ok=True)
    (BATCH/"build_root.txt").write_text(str(ROOT)+"\n",newline="\n")
    binary=Path((BATCH/"new_binary.txt").read_text().strip())
    assert sha(binary)=="5c4da210a628f6e59dce6830a77b03c8736fd0bbf3211cead63664a98d9eb03d"
    with (OLD/"attempts.csv").open(newline="") as f:
        plan=[r for r in csv.DictReader(f) if r["selected"]=="1"]
    assert len(plan)==28 and all(r["role"]=="formal" and r["exit"]=="0" for r in plan)
    for r in plan:
        path=OLD/r["path"]
        meta=json.loads((path/"launch.json").read_text())
        assert sha(path/"command.txt")==r["command_sha256"] and meta["argv"][0]==str(binary)
        model=(path/"system_used.py").read_text()
        assert model==(OLD/"system_pulse.py").read_text() and "probe.schedule_halfopen()" in model
        run=json.loads((path/"run.json").read_text())
        assert (run["roi_start"],run["roi_end"],run["clock_period_ticks"],run["budget_period"])==(25_000_000_000,35_000_000_000,1000,24)
        assert any((path/n).exists() for n in ("probe_halfopen.jsonl","probe_halfopen.jsonl.gz"))
        assert (path/"config.ini").exists() and any((path/n).exists() for n in ("simulation.log","simulation.log.gz"))
    archive={r["case"]:str(OLD/r["path"]) for r in plan}
    (BATCH/"frozen_refs.json").write_text(json.dumps(archive,indent=2)+"\n",newline="\n")
    (BATCH/"frozen_reference_attempts.csv").write_bytes((OLD/"attempts.csv").read_bytes())
    patches=[]
    patches.append(install("schedule.py",[
        ("ROI = 10_000\n","ROI = 10_000\nARM = {'a': (0, False), 'b0': (1, False), 'b1': (2, False), 'r0': (1, True), 'r1': (2, True), 'b01': (3, False)}\nSINGLE = ('b0','b1','r0','r1')\n"),
        ("    window_us: int = ROI\n","    window_us: int = ROI\n    arm: str = 'a'\n"),
        ('return {"U": "cpu-only", "A": "none", "B": "dual-pause"}[self.kind]',
         'return {"U": "cpu-only", "A": "none", "B": self.arm}[self.kind]'),
        ('        *(Case(f"{i}-{kind}", i, kind) for i in ONSETS for kind in ("U", "A")),\n'
         '        *(Case(f"{i}-B-t{t:04d}", i, "B", t) for i, onsets in ONSETS.items() for t in onsets),',
         '        Case(f"{i}-{arm}-t{t:04d}", i, "B", t, arm=arm)\n'
         '        for i, onsets in ONSETS.items() for t in onsets for arm in SINGLE'),
    ]))
    patches.append(install("system_pulse.py",[
        ('    parser.add_argument("--pulse-onset-us", type=int)\n',
         '    parser.add_argument("--pulse-onset-us", type=int)\n'
         '    parser.add_argument("--pulse-arm", choices=("b0","b1","r0","r1","b01"), default="b01")\n'),
        ('    info.update(pulse_input=args.pulse_input, pulse_onset_us=args.pulse_onset_us, probe_rows=probe.close())',
         '    info.update(pulse_input=args.pulse_input, pulse_onset_us=args.pulse_onset_us,\n'
         '                pulse_arm=args.pulse_arm, probe_rows=probe.close())'),
    ]))
    patches.append(install("pulse_driver.py",[
        ("from schedule import ONSETS, HOLD, ROI, sample_offsets","from schedule import ARM, ONSETS, HOLD, ROI, sample_offsets"),
        ('            self.mask = 3\n            self.edges = {onset: (3, False, "pause"), onset + HOLD * US: (0, False, "resume")}',
         '            self.mask, self.borrow = ARM[args.pulse_arm]\n'
         '            self.edges = {onset: (self.mask, self.borrow, "pause"), onset + HOLD * US: (0, False, "resume")}'),
    ]))
    patches.append(install("runner_support.py",[
        ('BINARY_FILE = BATCH / "new_binary.txt"\n','BINARY_FILE = BATCH / "new_binary.txt"\n\ndef frozen(name):\n'
         '    return Path(json.loads((BATCH/"frozen_refs.json").read_text())[name])\n'),
        ('    source = historical(case) / "command.txt"','    source = frozen(f"{case.input}-B-t{case.onset_us:04d}") / "command.txt"'),
        ('    updated.extend(("--pulse-input", case.input))\n    if case.kind == "B":\n        updated.extend(("--pulse-onset-us", str(case.onset_us)))',
         '    assert updated[updated.index("--pulse-input")+1]==case.input\n'
         '    assert int(updated[updated.index("--pulse-onset-us")+1])==case.onset_us\n'
         '    updated.extend(("--pulse-arm",case.arm))'),
        ('"kind": case.kind, "window_us": case.window_us', '"kind": "single-pause", "arm": case.arm, "window_us": case.window_us'),
        ('assert 1 <= args.jobs <= 9','assert 1 <= args.jobs <= 12'),
    ]))
    patches.append(install("audit_cases.py",[
        ('from schedule import G, HOLD, ROI, plan, sample_offsets','from schedule import ARM, G, HOLD, ROI, plan, sample_offsets'),
        ('    assert meta["pulse_input"] == case.input and meta["pulse_onset_us"] == (case.onset_us or None)',
         '    assert meta["pulse_input"] == case.input and meta["pulse_onset_us"] == (case.onset_us or None)\n'
         '    assert meta["pulse_arm"] == case.arm'),
        ('"pause",[3,0])','"pause",list(map(int,ARM[case.arm])))'),
        ('result["mode"]="cpu-only" if case.kind=="U" else ("none" if case.kind=="A" else "dual-pause")','result["mode"]=case.mode'),
    ]))
    (BATCH/"configuration.patch").write_text("".join(patches),newline="\n")
    print("PASS binary, 28 eligible formal references, historical argv/config and pre-event snapshots.",flush=True)

if __name__=="__main__":
    main()
