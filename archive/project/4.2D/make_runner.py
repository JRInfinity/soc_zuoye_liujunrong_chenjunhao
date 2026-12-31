
"""Adapt the 4.1 runner while retaining frozen binary and workload paths."""
import difflib
from prepare import DIR, SOURCE
original = (SOURCE/"run.py").read_text()
modified = original[:]
def replace(a,b):
    global modified
    if modified.count(a) != 1:
        raise ValueError(a)
    modified = modified.replace(a,b)
replace("from prepare import DIR, EPOCH_NS, OLD, PROJECT", "from prepare import DIR, PROJECT, T, read_csv, source_run")
start=modified.index("def plan(group):")
end=modified.index("def launch(", start)
modified=modified[:start]+'''def plan(group):
    ref = [("regression-p500-c2", "c2", 500, 100)]
    baselines = [(f"p{phase}-s{sample}-cpu-only", "cpu-only", phase, sample)
                 for phase, sample in product((500, 100), (50, 200))]
    mods = ["c3p4", "c3p8", "c3ref"]
    if int(read_csv(DIR/"preregistration.csv")[0]["guard_required"]):
        mods.append("c3guard")
    alpha = [(f"p{phase}-s100-{mode}", mode, phase, 100)
             for phase, mode in product((5000, 500, 100), mods)]
    beta = [(f"p{phase}-s{sample}-{mode}", mode, phase, sample)
            for phase, sample, mode in product((500, 100), (50, 200), ("c2", "c3p4", "c3p8"))]
    return {"regression": ref, "main": baselines+alpha+beta, "all": ref+baselines+alpha+beta}[group]

'''+modified[end:]
replace("def launch(case, mode, phase, slices):", '''def launch(case, mode, phase, sample):
    slices = 800 if sample == 50 else 400''')
start=modified.index("    original=shlex.split")
end=modified.index("    for k,v in opts.items():", start)
modified=modified[:start]+'''    original=shlex.split((source_run(f"p{phase}-c2")/"command.txt").read_text())
    config=DIR/"system_sample.py"
    args=[original[0], f"--outdir={local}", str(config), *original[3:]]
    opts={"--roi-slices": slices, "--feedback-sample-us": sample,
          "--mode": "cpu-only" if mode=="cpu-only" else "performance"}
    if mode=="cpu-only":
        opts.update({"--feedback-baseline": None, "--feedback-up-confirm": None})
    if mode.startswith("c3"):
        opts.update({"--feedback-severe-threshold": 1.30 if mode=="c3ref" else T,
                     "--feedback-severe-step": 4 if mode=="c3p4" else 8,
                     "--feedback-severe-min-misses": 32 if mode=="c3guard" else 0})
'''+modified[end:]
replace('"phase_us":phase,"slices":slices,','"phase_us":phase,"sample_us":sample,"slices":slices,')
replace('p.add_argument("group",choices=("probes","main"))','p.add_argument("group",choices=("regression","main"))')
(DIR/"run.py").write_text(modified)
(DIR/"runner.diff").write_text("".join(difflib.unified_diff(original.splitlines(True),modified.splitlines(True),
                                     fromfile="4.1/run.py",tofile="4.2D/run.py")))
