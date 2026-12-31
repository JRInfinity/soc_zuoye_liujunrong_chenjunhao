from dataclasses import dataclass
from pathlib import Path
import shlex

BATCH=Path(__file__).resolve().parent
ROOT=Path('build-work').resolve()/BATCH.name
PROJECT=BATCH.parent
V41=PROJECT/"4.1"
V42=PROJECT/"4.2D"
BLIND=PROJECT/"4.2V"
A43=PROJECT/"4.3A"
B43=PROJECT/"4.3B"
BINARY=Path((BATCH/"new_binary.txt").read_text().strip())
BINARY_SHA="5c4da210a628f6e59dce6830a77b03c8736fd0bbf3211cead63664a98d9eb03d"
T=5.349676061813812
CAL_OLD=V41/"runs/calibration/attempt-02/stats.txt"
PARENT=Path((V41/"build_root.txt").read_text().strip())
BLIND_ROOT=Path((BLIND/"build_root.txt").read_text().strip())
REGULAR=("cpu-only","fixed24","fixed28","fixed32","fixed36","fixed40","c2","c3p8")
ONLINE=("p500","p1000","p2000","q500","q1000","q2000","demand","hybrid","alert","rd","rh")
INPUTS=("D5","D1",*(f"{s}{l}{h}" for s in "cd" for l in "SA" for h in (75,90)))
US=1_000_000
EPOCH=25_000*US


@dataclass(frozen=True)
class Case:
    name:str
    input:str
    mode:str
    kind:str
    window_us:int=40_000

    @property
    def seed(self):
        return self.input[0] if self.input[0] in "cd" else "original"

    @property
    def layout(self):
        return self.input[1] if self.input[0] in "cd" and self.kind!="calibration" else "sync"

    @property
    def hz(self):
        return 90 if self.input.endswith("90") else 75

    @property
    def phase(self):
        if self.input=="D5" or self.kind=="calibration":
            return 5000
        return 100 if self.input=="D1" else 500

    @property
    def reuse(self):
        return self.kind=="main" and self.seed=="original" and self.mode in REGULAR


def mains():
    return [Case(f"{load}-{mode}",load,mode,"main") for load in INPUTS for mode in (*REGULAR,*ONLINE)]


def preflights():
    return [*(Case(f"seed-{s}",f"{s}S75","seed","seed-probe",0) for s in "cd"),
            *(Case(f"cal-{s}",f"{s}S75","cpu-only","calibration",10_000) for s in "cd"),
            Case("reg-D5-c2","D5","c2","regression"),Case("reg-D1-c3p8","D1","c3p8","regression")]


def historical(case):
    if case.mode=="c3p8":
        return V42/"runs"/f"p{case.phase}-s100-c3p8"/"attempt-01"
    return V41/"runs"/f"p{case.phase}-{case.mode}"/"attempt-01"


def config_path():
    return BATCH/"system_online.py"


def arguments(case,dest):
    head=[str(BINARY),f"--outdir={dest}"]
    if case.kind=="seed-probe":
        return [*head,str(BATCH/"probe_config.py"),"--binary",str(ROOT/"inputs"/case.seed/"probe")]
    old=shlex.split((V41/"runs/p5000-fixed24/attempt-01/command.txt").read_text())
    args=[*head,str(config_path()),*old[3:]]
    options={
      "--gem5-source":BINARY.parents[2],"--mode":"cpu-only" if case.mode=="cpu-only" else "performance",
      "--roi-slices":case.window_us//100,"--roi-ticks":case.window_us*US,"--stream-fps":case.hz,
      "--feedback-max-period":68 if case.hz==75 else 56,
      "--binary":PARENT/"workload/pointer_chase" if case.seed=="original" else ROOT/"inputs"/case.seed/"pointer_chase",
      "--binary-second":PARENT/"workload"/f"phase{case.phase}" if case.layout=="sync" else BLIND_ROOT/"inputs"/f"blind-{case.layout}",
      "--dynamic-phase-us":case.phase,"--blind-first-cpu3-us":{"S":50,"A":300}.get(case.layout),
      "--budget-period":int(case.mode[5:]) if case.mode.startswith("fixed") else 24,
      "--online-mode":case.mode if case.mode in ONLINE else None,
    }
    if case.mode in ("c2","c3p8"):
        options.update({"--feedback-baseline":CAL_OLD if case.seed=="original" else BATCH/f"cal-{case.seed}.stats",
                        "--feedback-up-confirm":2,"--feedback-sample-us":100})
    if case.mode=="c3p8":
        options.update({"--feedback-severe-threshold":T,"--feedback-severe-step":8})
    if case.mode in ("demand","hybrid","alert"):
        options["--online-calibration"]=BATCH/f"cal-{case.seed}.json"
    if case.mode in ("rd","rh"):
        options["--online-replay"]=BATCH/"schedules"/f"{case.input}-{case.mode}.json"
    for flag,value in options.items():
        while flag in args:
            i=args.index(flag)
            del args[i:i+2]
        if value is not None:
            args.extend((flag,str(value)))
    return args
