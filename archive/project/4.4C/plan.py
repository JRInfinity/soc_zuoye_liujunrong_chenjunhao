"""Frozen 4.4C inputs, roles and effective command-line options."""
from dataclasses import dataclass
from itertools import product
from pathlib import Path
import shlex

BATCH=Path(__file__).resolve().parent
PROJECT=BATCH.parent
ROOT=Path('build-work').resolve()/BATCH.name
V41=PROJECT/"4.1"
BLIND=PROJECT/"4.2V"
C43=PROJECT/"4.3C"
B44=PROJECT/"4.4B"
BINARY=Path((BATCH/"new_binary.txt").read_text().strip())
BINARY_SHA="7a44fe1dfe604938f9088c2fdf0456db5f490b729a70f916568135b0b10bb51f"
BLIND_ROOT=Path((BLIND/"build_root.txt").read_text().strip())
CAL_OLD=None
T=None
US=1_000_000
EPOCH=25_000*US
ADDRS=("O","SDn","SDs","HDn","HDs")
REGULAR=("cpu-only","fixed24","fixed28","fixed32","fixed36","fixed40")
ONLINE=("one0","one1","alt","both","bank","active","neutral","probe")
SEEDS={"e":0x69da093c113d3b59,"f":0x69da093c113d3bed}

@dataclass(frozen=True)
class Case:
    seed:str
    hz:int
    addr:str
    mode:str
    kind:str="main"
    window_us:int=40000
    reference:str=""

    @property
    def input(self):
        return f"{self.seed}{self.hz}{self.addr}"

    @property
    def name(self):
        return f"{self.input}-{self.mode}" if self.kind=="main" else f"{self.kind}-{self.input}-{self.mode}"

    @property
    def phase(self):
        return 5000 if self.reference=="mapped" else 500

    @property
    def layout(self):
        return "sync" if self.reference=="mapped" else "A"

    @property
    def reuse(self):
        return False

    @property
    def base_case(self):
        return f"{self.input}-cpu-only"

    @property
    def period(self):
        return int(self.mode[5:]) if self.mode.startswith("fixed") else 24


def mains():
    return [Case(s,h,a,m) for s,h,a,m in product(SEEDS,(75,90),ADDRS,(*REGULAR,*ONLINE))]


def probes():
    return [Case(s,75,a,"cpu-only","seed",0 if a=="O" else 200) for s,a in product(SEEDS,("O","SDn","HDn"))]


def preflights():
    return [
        Case("c",75,"O","fixed24","regression",40000,"native"),
        Case("original",75,"HDs","fixed24","regression",10000,"mapped"),
        *(Case("e",75,"HDn",mode,"smoke",3000) for mode in ONLINE),
    ]


def historical(case):
    if case.reference=="native":
        return C43/"runs/cA75-fixed24/attempt-01"
    if case.reference=="mapped":
        return B44/"runs/HDs-a/attempt-01"
    raise KeyError(case)


def replace_options(args, options):
    for flag,value in options.items():
        while flag in args:
            i=args.index(flag)
            del args[i:i+2]
        if value is not None:
            args.extend((flag,str(value)))


def arguments(case,dest):
    head=[str(BINARY),f"--outdir={dest}"]
    work=ROOT/"inputs"/case.seed
    if case.kind=="seed" and case.addr=="O":
        return [*head,str(BATCH/"probe_config.py"),"--binary",str(work/"probe-O")]
    donor=historical(case) if case.reference else C43/"runs/cA75-fixed24/attempt-01"
    old=shlex.split((donor/"command.txt").read_text())
    assert old[1].startswith("--outdir=") and old[2].endswith(".py")
    args=old[3:]
    ordinary=work/"pointer-O" if not case.reference else Path(args[args.index("--binary")+1])
    mapped=(work/("probe-SH" if case.kind=="seed" else "pointer-SH")) if case.addr!="O" and not case.reference else None
    if case.reference=="mapped":
        mapped=Path(args[args.index("--cpu0-binary")+1])
    replace_options(args,{
        "--gem5-source":BINARY.parents[2],
        "--mode":"cpu-only" if case.mode=="cpu-only" else "performance",
        "--roi-slices":case.window_us//100, "--roi-ticks":case.window_us*US,
        "--stream-fps":case.hz, "--feedback-max-period":68 if case.hz==75 else 56,
        "--binary":ordinary, "--cpu0-binary":mapped, "--layout":"off" if case.addr=="O" else case.addr,
        "--binary-second":(
            Path(args[args.index("--binary-second")+1]) if case.reference else BLIND_ROOT/"inputs/blind-A"
        ),
        "--dynamic-phase-us":case.phase, "--blind-first-cpu3-us":300 if not case.reference=="mapped" else None,
        "--budget-period":case.period, "--pulse-input":None, "--pulse-arm":None,
        "--map-probe":"chain" if case.kind=="seed" else None,
        "--direction-mode":case.mode if case.mode in ONLINE else None,
        "--legacy-clock":case.layout if case.reference=="mapped" else None,
    })
    return [*head,str(BATCH/"system_direction.py"),*args]

