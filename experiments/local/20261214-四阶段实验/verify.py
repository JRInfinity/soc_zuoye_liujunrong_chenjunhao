"""Offline verification, by default read-only in the supplied working directory.

With Python >=3.10: python -B verify.py
A private scratch copy is used for the recomputation. No gem5 build is required.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
from hashlib import sha256
from subprocess import run
from xml.etree import ElementTree as ET
import csv
import re
import sys

HERE=Path(__file__).resolve().parent
MANIFEST='SHA256SUMS.txt'


def files(root):
    return sorted(p for p in root.rglob('*') if p.is_file()
                  and p.relative_to(root).as_posix()!=MANIFEST
                  and '__pycache__' not in p.parts and p.suffix!='.pyc')


def digest(root):
    return {p.relative_to(root).as_posix():sha256(p.read_bytes()).hexdigest() for p in files(root)}


def verify_manifest():
    entries=(HERE/MANIFEST).read_text(encoding='utf-8').splitlines()
    expected={}
    for line in entries:
        h,p=line.split('  ',1)
        assert p not in expected and len(h)==64
        expected[p]=h
    actual=digest(HERE)
    missing=set(expected)-set(actual)
    changed=[k for k in expected if k in actual and expected[k]!=actual[k]]
    assert not missing and not changed,("Missing",sorted(missing),"Changed",changed)
    extras=sorted(set(actual)-set(expected))
    if extras:print('Unlisted user files ignored:',len(extras))
    print("SHA-256 matched",len(expected),"files",flush=True)
    return expected


def static_tests():
    refs=0
    svgs=0
    csvs=0
    for md in HERE.rglob('*.md'):
        for target in re.findall(r'!?\[[^\]]*\]\(([^)]+)\)',md.read_text(encoding="utf-8")):
            if target.startswith(("http://","https://","#")):continue
            p=md.parent/target.strip('<>').split('#')[0]
            assert p.resolve().is_relative_to(HERE) and p.exists(),(md,target)
            refs+=1
    for fig in (HERE/'图表').glob("*.svg"):
        root=ET.parse(fig).getroot()
        ids=[it.get('id') for it in root.iter() if it.get('id')]
        assert len(set(ids))==len(ids)
        png=fig.with_suffix('.png').read_bytes()
        assert png.startswith(b"\x89PNG\r\n\x1a\n") and int.from_bytes(png[16:20],'big')==int(root.get('width'))*2
        assert int.from_bytes(png[20:24],'big')==int(root.get('height'))*2
        svgs+=1
    for p in files(HERE):
        if p.suffix.lower()!='.csv':continue
        with p.open("r",encoding="utf-8-sig",newline="") as f:
            it=csv.reader(f,strict=True)
            head=next(it)
            assert all(head) and len(head)==len(set(head)),p.name
            num=0
            for num,row in enumerate(it,1):
                assert len(row)==len(head),(p,num)
            assert num>0,p
        csvs+=1
    print("Checked local links:",refs,"figure pairs:",svgs,"CSV tables:",csvs,flush=True)


def compute(draft=False):
    from reference_check import analyze as original
    from stage1_check import analyze as s1
    from stage2_check import analyze as s2
    from stage3_check import analyze as s3
    from holdout_design import generate as design
    from seed_order import check as seeds
    from npu_reference import generate as nref
    from architecture import architecture
    from figures import cross
    from devplot import development
    from timeline import timeline
    from catalog import build
    from inventory import inventory
    original()
    s1()
    s2()
    s3()
    design()
    seeds()
    nref()
    architecture()
    cross()
    development()
    for phase in ('original','half'):timeline(phase)
    def included(name):
        return not draft or (HERE/'data'/name).exists()
    if included('s4a_tracks.csv'):
        from stage4a_check import analyze as s4a
        from holdout_plot import holdout
        s4a()
        holdout()
        from equal_budget import design as matched_budget
        matched_budget()
    if included('s3b_results.csv'):
        from stage3b_check import analyze as test_permutations
        from sequence_plot import plot as compare_order
        test_permutations()
        compare_order()
        from deadline_audit import events as missed
        from deadline_plot import plot as late_reads
        missed()
        late_reads()
    if included('s4s_results.csv'):
        from stage4s_check import ablation
        from tradeoffs import count as trade
        from static_plot import plot as fixed_rates
        ablation()
        trade()
        fixed_rates()
        from service_margin import explain as locate
        from margin_plot import plot as illustrate
        locate()
        illustrate()
    if included('s4b_results.csv'):
        from stage4b_check import analyze as s4b
        from long_evidence import matched as inspect_time
        from long_plot import lines as cumulative_plot
        from long_dynamics import dynamics
        s4b()
        inspect_time()
        dynamics()
        cumulative_plot()
    if included('s4c_functional.csv'):
        from stage4c_check import check as micro
        micro()
        from timing_plot import plot as show_rows
        show_rows()
    if included('s4c_requests.csv'):
        from model_audit import audit as tests
        tests(draft)
    if included('s4c_diff_summary.csv'):
        from build_evidence import validate as model_files
        model_files()
        from model_source import rebuild
        rebuild(draft=draft)
    if included('warm_results.csv'):
        from warmup_check import analyze as common
        from warm_paths import analyze as paths
        from warm_plot import plot as draw_warm
        common()
        paths()
        draw_warm()
    if included('gran_results.csv'):
        from granularity_check import analyze as row
        from granularity_plot import plot as row_summary
        row()
        row_summary()
    if included('rr_results.csv'):
        from rr_check import audit as rr_audit
        rr_audit()
    if included('switch_results.csv'):
        from switch_check import analyze as classify_start
        classify_start()
        from switch_plot import plot as compare_phases
        compare_phases()
    if included('switch_diff_summary.csv'):
        from switch_source import check as reconstruct_switch
        reconstruct_switch()
    if included('dram_results.csv'):
        from dram_check import audit as memory_controller
        memory_controller()
    if included('dram_thresholds.csv'):
        from precision import audit as check_threshold
        check_threshold()
    from dram_snapshot import audit as compare_memory_example
    compare_memory_example(draft)
    from snapshot_plot import plot as graph_snapshot
    graph_snapshot()
    if included('dram_ipc.csv'):
        from cpu_windows import samples
        samples()
    if included('dram_thresholds.csv'):
        from core_instructions import audit as recover_instructions
        recover_instructions()
    if included('dram_masks.csv'):
        from core_attribution import count as slow_cores
        slow_cores()
        from dram_groups import group as controller_groups
        controller_groups()
        from dram_plot import plot as plot_controller
        plot_controller()
    from control_sources import sources
    sources(draft)
    from flow_ledger import effects
    effects(draft)
    if included('dram_sources.csv'):
        from dram_owners import audit as check_requestors
        check_requestors()
        from precision import delivered as receipt2f
        receipt2f()
        from work_units import analyze as work
        work()
        from units_plot import plot as plot_contributions
        plot_contributions()
    from who_benefits import compare_devices
    compare_devices(draft)
    if included('switch_results.csv'):
        from rejections import explain as checks_failed
        checks_failed()
    if included('rr_results.csv'):
        from rotation_plot import plot as rr_plot
        rr_plot()
    if included('pc_fingerprints.csv'):
        from pc_integrity import audit as cross_computers
        cross_computers()
    if included('dram_sources.csv'):
        from report_checks import check as published
        published()
    from challenge_checks import challenge
    challenge(draft)
    build(draft)
    inventory()


def verify(draft=False):
    expected=verify_manifest()
    static_tests()
    from inventory import generators,NAME
    omit=set(generators())|{NAME,'实验结果查询.html','混合负载总表.csv','实验批次统计.csv','四种策略作图表.csv'}
    omit.update(n for n in expected if n.startswith('图表/') and n.endswith('.svg'))
    if draft:omit.intersection_update(expected)
    assert omit<=expected.keys(),sorted(omit-expected.keys())
    with TemporaryDirectory(prefix='soc-final-verify-') as td:
        dst=Path(td)/'copy'
        assert not dst.exists() and dst.parent.resolve()==Path(td).resolve()
        # Copy only files listed in the verified manifest. No execution of gem5 or reference binaries.
        for name in expected:
            if name in omit:continue
            dest=dst/name
            assert dest.resolve().is_relative_to(dst.resolve())
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes((HERE/name).read_bytes())
        print('Regenerating',len(omit),'outputs in an empty scratch copy using only inputs and scripts.',flush=True)
        run([sys.executable,"-X","utf8","-B",str(dst/'verify.py'),'--draft' if draft else '--regenerate'],check=True,cwd=dst)
        after=digest(dst)
        assert expected.keys()==after.keys(),(expected.keys()^after.keys())
        for name,h in expected.items():
            if after[name]==h:continue
            a,b=HERE/name,dst/name
            # SVG serialization can use the platform's line endings.
            assert a.suffix in ('.svg','.md','.html') and a.read_bytes().replace(b'\r\n',b'\n')==b.read_bytes().replace(b'\r\n',b'\n'),name
    print('DRAFT PASS.' if draft else 'PASS.', 'Numerical checks and regenerated tables agree with the portable archive.')


if __name__=='__main__':
    if not __debug__ or sys.version_info<(3,10):
        raise RuntimeError('Run Python 3.10 or newer without -O.')
    if sys.argv[1:]==['--regenerate']:compute()
    elif sys.argv[1:]==['--draft']:compute(True)
    elif not sys.argv[1:]:verify()
    else:raise SystemExit('Usage: python -B verify.py')
