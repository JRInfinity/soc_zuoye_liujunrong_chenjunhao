"""Prepare a study plan and four --budget-track arguments. Does not run gem5."""
import csv
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT.parent / "20261213-实时访存调度" / "data"


def read(filename):
    with (DATA / filename).open(encoding="utf-8-sig", newline="") as src:
        return list(csv.DictReader(src))


def generate():
    if not __debug__:
        raise RuntimeError("Do not disable assertions.")
    records = {r["case"]: r for r in read("phase_holdout.csv")}
    paths = read("phase_feedback.csv")
    halves = read("phase_feedback_halves.csv")
    assert len(paths) == 4
    assert {r["case"] for r in paths} == {
        f"f75-c256-{ph}-{p}" for ph in ("original","half") for p in ("rt","guard1024")
    }
    directory = ROOT / "tracks"
    directory.mkdir(exist_ok=True)
    plan = []
    for path in sorted(paths, key=lambda r: r["case"]):
        source = path["case"]
        ref = records[source]
        ph, origin = ref["phase"], ref["policy"]
        assert ref["fps"]=="75" and ref["cycles"]=="256" and ref["cap"]=="68"
        assert int(ref["isp_phase_ticks"]) == {"original":0, "half":6790123}[ph]
        p = list(map(int, path["periods"].split("|")))
        assert len(p)==len(path["feedback"])==len(path["worst_cores"])==340
        assert set(path["worst_cores"])<=set("0123") and set(path["feedback"])<=set("UDH")
        assert p[0]==24 and max(p)==int(ref["peak_period"])
        assert all(8<=x<=68 and x%4==0 for x in p)
        for now, d, nxt in zip(p[:-1], path["feedback"][:-1], p[1:], strict=True):
            assert nxt==min(68,max(8,now+{"U":4,"D":-4,"H":0}[d]))
        parts = sorted((r for r in halves if r["case"]==source),key=lambda r:int(r["begin_us"]))
        assert len(parts)==2 and sum(int(r["measured_slots"]) for r in parts)==int(ref["slots"])
        for j,part in enumerate(parts):
            assert int(part["begin_us"])==17000*j and int(part["end_us"])==17000*(j+1)
            assert round(sum(p[170*j:170*(j+1)])/170,6)==float(part["mean_active_cycles"])
        out=directory/(source+".txt")
        out.write_bytes(",".join(map(str,p)).encode("ascii"))
        assert [int(x) for x in out.read_text().split(",")]==p
        sha=hashlib.sha256(out.read_bytes()).hexdigest()
        for chooser in ("rt","guard1024","slack4"):
            stage = "A" if chooser==origin else "C" if chooser=="slack4" else "B"
            plan.append(dict(stage=stage,case=f"{stage}-{ph}-{origin}-to-{chooser}",
                mode="replay",phase=ph,isp_phase_ticks=ref["isp_phase_ticks"],track_source=source,
                track_file=out.relative_to(ROOT).as_posix(),track_sha256=sha,
                expected_slots=ref["slots"],expected_npu0_if_reproduction=ref["npu0_tiles"] if stage=="A" else "",
                expected_npu1_if_reproduction=ref["npu1_tiles"] if stage=="A" else "",
                dma_policy="rt" if chooser=="rt" else "slack",dma_service="4us" if chooser!="rt" else "",
                media_guard_tail="1024ns" if chooser=="guard1024" else "",
                live_feedback_max_period="",fps=75,compute0=256,compute1=256,
                initial_period=24,roi_us=34000,slices=340,status="planned"))
        if origin=="guard1024":
            plan.append(dict(plan[-1],stage="D",case=f"D-{ph}-live-slack4",mode="live",
                             track_source="",track_file="",track_sha256="",expected_slots="",
                             live_feedback_max_period=68))
    plan.sort(key=lambda r:r["case"])
    assert len({r["case"] for r in plan})==len(plan)==14
    assert [sum(r["stage"]==s for r in plan) for s in "ABCD"]==[4,4,4,2]
    with (ROOT/"first_batch.csv").open("w",encoding="utf-8-sig",newline="") as dst:
        w=csv.DictWriter(dst,fieldnames=list(plan[0]))
        w.writeheader()
        w.writerows(plan)
    print("4 tracks, 1,356 transitions checked. 12 replays + 2 live controls planned. No gem5 launched.")


if __name__=="__main__":
    generate()
