"""Read-only, no packages, no gem5; run with Python 3.10+ (not -O)."""
from pathlib import Path
import hashlib,gzip,csv,sys,json,io
from fractions import Fraction as Q
from itertools import groupby
from collections import defaultdict
if not __debug__: raise RuntimeError('Disable -O to run assertions.')
root=Path(__file__).resolve().parent
def rows(name):
    p=root/name
    with (gzip.open if str(p).endswith('.gz') else open)(p,'rt',encoding='utf-8-sig',newline='') as f:
        yield from csv.DictReader(f)
def digest(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        while b:=f.read(1<<20):h.update(b)
    return h.hexdigest()
def validate():
    if (root/'content.csv').exists():
        entries=list(rows('content.csv'));seen=set()
        for z in entries:
            p=root/z['path']
            assert p.resolve().is_relative_to(root) and z['path'] not in seen
            assert p.stat().st_size==int(z['bytes']) and digest(p)==z['sha256'],p
            seen.add(z['path'])
        print('PASS payload SHA256',len(entries))
    import re
    for doc in ['README.md','REPORT.md','PROCESS.md']:
        for link in re.findall(r'\]\(([^)]+)\)',(root/doc).read_text(encoding='utf8')):
            assert (root/link).is_file(),(doc,link)
    print('PASS navigation')
    for name in ['regression','firmware','validation']:
        for line in (root/(name+'.sha256')).read_text().splitlines():
            h,file=line.split(None,1)
            assert digest(root/file)==h,file
    if (root/'transfer/csv_fingerprints.csv').is_file():
        for e in rows('transfer/csv_fingerprints.csv'):
            dest=io.StringIO(newline='')
            with open(root/'transfer'/e['file'],newline='',encoding='utf8') as src:
                raw=list(csv.reader(src))
            assert int(e['rows'])==len(raw)-1 and {len(r) for r in raw}=={int(e['cols'])}
            parts=sorted((root/'transfer').glob(Path(e['file']).stem+'-part*.csv'))
            pieces=[raw[0]]
            for path in parts:
                with path.open(newline='',encoding='utf8') as f:tab=list(csv.reader(f))
                assert tab[0]==raw[0] and path.stat().st_size<11000
                pieces.extend(tab[1:])
            assert pieces==raw
            csv.writer(dest,lineterminator='\n').writerows(raw)
            assert hashlib.sha256(dest.getvalue().encode()).hexdigest()==e['sha256']
        print('PASS rejoined transfer CSV')
    for p in root.rglob('*.py'):
        if 'delivery' in p.relative_to(root).parts:continue
        if 'runs' in p.parts and p.name!='system_used.py':continue
        compile(p.read_bytes(),str(p),'exec')
    cal=list(rows('upstream/calibration.csv'))
    samples=list(rows('evidence/4.2M/probe_l1d_coarse.csv'))
    assert len(samples)==400 and len(cal)==4
    for i,z in enumerate(cal):
        for key,orig in [('targets','targets'),('wait','target_ticks'),('wait','native_miss_ticks')]:
            assert int(z[key])==sum(int(x[orig]) for x in samples if int(x['cpu'])==i)
    planned={r['case']:r for r in rows('cases.csv')}
    summary={r['case']:r for r in rows('tables/summary.csv')}
    masks={r['case']:r['low_mask'] for r in rows('tables/low_masks.csv')}
    launches=[r for r in rows('tables/attempts.csv') if r['selected']=='1']
    tests={r['case']:r for r in launches if r['kind']=='main'}
    assert len(launches)==199 and len(planned)==192 and set(planned)==set(summary)==set(masks)==set(tests)
    acks={r['case']:r for r in rows('reviewC/combined/raw_receipts.csv')}
    regression={r['case']:r for r in rows('reviewC/regression-01/regression.csv')}
    assert len(regression)==7 and all(int(z['mismatches'])==0 for z in regression.values())
    assert len(acks)==192 and set(acks)==set(planned)
    mono={}; pid=set()
    for r in launches:
        c=r['case']; p=root/r['path'];a=(acks if c in acks else regression)[c]
        assert r['exit']=='0' and a['stats_sha256']==r['stats_sha256'] and digest(p/'command.txt')==r['command_sha256']
        rec=json.loads((p/'receipt.json').read_text(encoding='utf8'))
        assert r['pid']==str(rec['gem5_pid']) and rec['exit']==0 and rec['case']==c and rec['ended']>=rec['started']
        assert digest(p/'system_used.py')==digest(root/Path(rec['argv'][2]).name)
        raw=[v for v in rec['raw'] if v['raw_file']=='stats.txt'][0]
        assert raw['raw_sha256']==r['stats_sha256'] and raw['raw_bytes']==int(r['stats_bytes'])
        if c in acks:
            assert r['command_sha256']==a['command_sha256'] and digest(p/'mapping.json')==a['mapping_sha256']
            assert int(a['native_windows'])==400 and a['simulator_sha256']=='fb9e8e1f8f3cf9045321b540d05068936600bf12f7c8da4fc6afab0fb3623bfc'
            obs=json.loads((root/'analysis'/c/r['attempt']/'audit.json').read_text(encoding='utf8'))
            s=summary[c]
            assert obs['intervals_checked']==400
            for k in ['slots','grants','natural_idle','gate_idle','mask0_us','mask1_us','isp_due','display_due','isp_loss','display_loss','npu0_requests','npu1_requests']:
                assert obs[k]==int(s[k]),(c,k)
            if s['role']!='U':
                for i in [0,1]:
                    assert Q(s[f'max_gap{i}_us'])*1000000==obs[f'npu{i}_max_gap_ps']
            cpu=tuple(int(s[f'cpu{i}_cycles']) for i in range(4))
            assert cpu==(40000000,)*4
    for z in rows('upstream/versions.csv'):
        assert digest(root/z['relative'])==z['sha256']
    for z in rows('evidence/inputs.csv'):
        assert digest(root/'evidence/inputs'/z['file'])==z['sha256']
    fwd=list(rows('tables/forwarding.csv'))
    jumps=list(rows('tables/chain_gaps.csv'))
    assert len(fwd)==108 and all(int(z['ingress'])==int(z['scheduled'])+int(z['pending_delta'])+int(z['source_forwarded']) and int(z['unexplained'])==0 and z['source_forwarded']==z['logical_order_skips'] for z in fwd)
    assert sum(len(z['expected_skips'].split('|')) for z in jumps)==sum(int(q['source_forwarded']) for q in fwd)
    for z in rows('tables/frozen_code.csv'):
        assert z['current']==z['original']==digest(root/z['file'])
    state=next(rows('reviewC/combined/status.csv'))
    assert [int(state[f]) for f in ('audited','windows','score_mismatches')]==[192,76800,0]
    state=next(rows('reviewC/crosscheck/status.csv'))
    assert [int(state[f]) for f in ('cases_compared','windows_compared','action_points_compared','mismatches')]==[192,76800,75840,0]
    for line in (root/'regress.pass').read_text().splitlines():
        h,f=line.split(None,1);assert h==digest(root/f)
    seq=[json.loads(s) for s in (root/'order.jsonl').read_text().splitlines()]
    assert [e['seq'] for e in seq]==list(range(1,len(seq)+1))
    proof=json.loads((root/'sealed.json').read_text())
    assert proof['validation']==digest(root/'validation.sha256') and proof['cases']==digest(root/'cases.csv') and proof['plan']==digest(root/'planned.jsonl')
    assert seq[proof['seq']-1]['event']=='seal'
    assert min(e['seq'] for e in seq if e['stage']=='holdout' and e['event']=='dispatch')>proof['seq']>max(e['seq'] for e in seq if e['stage']=='regress')
    assert set(planned)=={e['case'] for e in seq if e['event']=='done' and e['ok'] and e['stage']=='holdout'}
    assert len(list(rows('tables/negative.csv')))==10
    print('PASS independent score and action comparisons, calibration, launch and raw anchors',len(launches))
    import subprocess
    for script in ('firmwareC/inventory.py','hardware56.py','offlineC/check_tables.py'):
        subprocess.run([sys.executable,'-I','-B','-X','utf8',str(root/script)]+(['--read-only','--quiet'] if script.startswith('offlineC/') else []),cwd=root,check=True)
    print('PASS local portable verification; full simulator traces and gem5 required for native re-audit and fresh runs.')
if __name__=='__main__':validate()
