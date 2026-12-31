"""Common lock for both holdout sets. No performance data from g/h is needed."""
from plan import *
from archive_io import digest,now
from native_support import table,csv_rows
from run import official
import sys,subprocess
F=BATCH/'freeze'
def verify_manifest():
    roster=csv_rows(BATCH/'manifest.csv')
    assert [dict((k,str(v)) for k,v in x.record().items()) for x in mains()]==roster
    assert [sum(x.group==g for x in mains()) for g in 'ABCD']==[24,8,100,112]
def is_input(p):
    return p in [x for x in (BINARY,BATCH/'PROTOCOL.md')] or p.is_file()
def do_seal():
    assert not F.exists()
    verify_manifest()
    assert not any((BATCH/'runs'/c.name).exists() for c in mains()[32:])
    assert not (BATCH/'probe_runs').exists()
    prev=[]
    for c in mains()[:32]+probes():
        path=official(c);assert path
        dd=BATCH/'analysis'/c.name/path.name
        q=json.loads((dd/'audit.json').read_text())
        assert q['intervals_checked']==c.window_us//100 and q['max_opportunity_error']==0
        if c.group=='A' and c.reference:
            reg=json.loads((dd/'regression.json').read_text());assert reg['differences']==0 and reg['native_segments']==400
        prev.append(dict(case=c.name,attempt=path.name,checked=q['intervals_checked'],exit=0,regression=int(c.group=='A' and bool(c.reference)),audit_sha256=digest(dd/'audit.json')[1]))
    assert sum(x['regression'] for x in prev)==12
    fws=csv_rows(BATCH/'engineering/expected_fingerprints.csv')
    for z in 'gh':
        m=next(t for t in fws if t['seed']==z)
        assert int(m['seed_hex'],16)==SEEDS[z] and int(m['unique_nodes'])==65536 and int(m['different_from_a_f'])==int(m['independent_shuffles_match'])==1
    assert len({r['full_sha256'] for r in fws})==3
    assert json.loads((BATCH/'engineering/static_audit.json').read_text())['errors']==0
    files={BATCH/n for n in ['PROTOCOL.md','manifest.csv','protocol.sha256','diagnostics.csv','plan.py','run.py','archive_io.py','campaign.py','launch.sh','system_direction.py','bank_control.py','direction_driver.py','probe_reference.py','single_schedule.py','single_address_layout.py','schedule.py','address_layout.py','upstream/calibration.csv','seal.py','load_fw.sh','holdout.sh','launch_holdout.sh','b_references.csv','bsource.py','args_policy.md','confirm_order.py','dev_cert.py','timing_checks.csv','stages/A/crosscheck.csv','stages/B/crosscheck.csv','stages/A/regression.csv']}
    files.update(p for p in (BATCH/'engineering').rglob('*') if p.is_file() and 'builds' not in p.parts and '__pycache__' not in p.parts)
    files.update(p for p in (BATCH/'inputs').glob('*.bits'))
    files.add(BINARY)
    files.update(p for p in (BATCH/'upstream').rglob('*') if p.is_file())
    files.add(BINARY.parents[2]/'configs/learning_gem5/part1/caches.py')
    files.add(PROJECT/'check_run.py')
    full=[]
    for c in mains()+probes():
        cmd=arguments(c,ROOT/'runs'/c.name/'attempt-01')
        for k in ('--input','--input-second','--binary','--cpu0-binary','--binary-second'):files.add(Path(cmd[cmd.index(k)+1]))
        if c.group in ('C','D'):
            full.append(dict(**c.record(),command=shlex.join(cmd),sha256=hashlib.sha256((shlex.join(cmd)+'\n').encode()).hexdigest()))
    assert len(full)==212
    assert all(is_input(p) for p in files),[p for p in files if not p.is_file()]
    assert digest(BINARY)[1]=='fb9e8e1f8f3cf9045321b540d05068936600bf12f7c8da4fc6afab0fb3623bfc'
    assert (BATCH/'upstream/calibration.csv').read_bytes()==(OLD/'upstream/calibration.csv').read_bytes()==(PREV/'upstream/calibration.csv').read_bytes()
    for ff in (ROOT/'firmware').glob('*'):assert ff.read_bytes()==(BATCH/'engineering/bin'/ff.name).read_bytes()
    F.mkdir()
    table(F/'development.csv',prev)
    table(F/'commands.csv',full)
    table(F/'roster.csv',[c.record() for c in mains()[32:]])
    (F/'timestamp.txt').write_text(now()+'\n')
    files.update(F.glob('*'))
    rows=[]
    for p in sorted(files):
        size,h=digest(p);rows.append(dict(path=str(p),bytes=size,sha256=h))
    table(F/'files.csv',rows)
    (F/'sealed.sha256').write_text(digest(F/'files.csv')[1]+'  freeze/files.csv\n')
    print(now(),'combined frozen',len(rows),len(full), (F/'sealed.sha256').read_text().strip())
def check():
    verify_manifest()
    assert digest(F/'files.csv')[1]==(F/'sealed.sha256').read_text().split()[0]
    ff=csv_rows(F/'files.csv')
    for r in ff:assert digest(Path(r['path']))==(int(r['bytes']),r['sha256']),r
    for c,r in zip(mains()[32:],csv_rows(F/'commands.csv'),strict=True):
        assert c.name==r['case'] and shlex.join(arguments(c,ROOT/'runs'/c.name/'attempt-01'))==r['command']
    print(now(),'checked',len(ff),'files; unchanged command plans 212')
if __name__=='__main__':
    if sys.argv[1]=='lock':do_seal()
    check()
