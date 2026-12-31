from plan import *
from native_support import open_raw,csv_rows,table,parse_stats
from archive_io import digest
from run import official
import gzip,shutil,platform
def read(p):return json.loads(p.read_text())
evidence=BATCH/'evidence';evidence.mkdir(exist_ok=True)
def calibration():
    d=PROJECT/'4.2M'
    a=d/'runs/m-calibration/attempt-01'
    w=evidence/'4.2M'
    w.mkdir(exist_ok=True)
    anchor=BATCH/'upstream/calibration.csv'
    assert len(set(digest(x) for x in [anchor,d/'calibration.csv',OLD/'upstream/calibration.csv',PREV/'upstream/calibration.csv',PRIOR/'upstream/calibration.csv']))==1
    for f in ['receipt.json','probe_schema.json','probe_l1d_coarse.csv','run.json','command.txt','switches.tsv']:
        target=w/f
        if not target.exists():shutil.copyfile(a/f,target)
        assert digest(a/f)==digest(target)
    meta=read(a/'receipt.json')
    assert meta['exit']==0
    for f in meta['raw']:
        if f['raw_file'] in ['stats.txt','probe.jsonl']:
            assert digest(a/f['file'],gzip.open)==(f['raw_bytes'],f['raw_sha256'])
    with open_raw(a,'probe.jsonl') as f:coarse=[json.loads(r) for r in f if json.loads(r)['tick']%100000000==0]
    assert len(coarse)==101
    native=parse_stats(a,set())
    assert len(native)==100
    l1=csv_rows(w/'probe_l1d_coarse.csv')
    assert len(l1)==400
    out=[]
    for i,row in enumerate(csv_rows(anchor)):
        z=[p for p in l1 if int(p['cpu'])==i]
        assert len(z)==100
        for k,(p,prev,curr) in enumerate(zip(z,coarse,coarse[1:]),1):
            keys=['inst','cycles','targets','target_ticks','cross_targets','cross_ticks','native_misses','native_miss_ticks']
            assert int(p['slice'])==k and [int(p[n]) for n in keys]==[end-start for end,start in zip(curr['cpu'][i],prev['cpu'][i])],(p,curr['cpu'][i])
            name=f'system.cpu{i}.dcache.ReadReq.missLatency::cpu{i}.data'
            assert int(p['target_ticks'])==int(p['native_miss_ticks'])==native[k*100*US].get(name,0)-native.get((k-1)*100*US,{}).get(name,0)
        for key,where in [('native_misses','miss'),('native_miss_ticks','native_wait'),('targets','targets'),('target_ticks','wait'),('cross_targets','strict_cross'),('cross_ticks','strict_cross_wait')]:
            assert int(row[where])==sum(int(p[key]) for p in z)
        out.append(dict(cpu=i,segments=100,targets=row['targets'],wait_ps=row['wait'],native_wait_ps=row['native_wait'],miss=row['miss'],differences=0))
    table(evidence/'calibration_check.csv',out)
    print('PASS calibration',out)
def dependencies():
    d=evidence/'inputs';d.mkdir(exist_ok=True)
    rows=[]
    def record(source,target=None):
        if target:
            if not target.exists():shutil.copyfile(source,target)
            assert digest(source)==digest(target)
        b,h=digest(source)
        rows.append(dict(source=str(source),snapshot=str(target.relative_to(BATCH)) if target else '',bytes=b,sha256=h))
    cs=mains()
    argv=arguments(cs[0],Path('/unused'))
    for arg in ['--binary','--binary-second','--cpu0-binary','--input','--input-second']:
        source=Path(argv[argv.index(arg)+1])
        record(source,d/source.name)
    for name in ['e-O.S','e-SH.S','blind_dynamic.S']:
        record(PRIOR/'engineering/sources'/name,d/name)
    for name in ['system_direction.py','direction_driver.py','bank_control.py','probe_reference.py','single_address_layout.py','single_schedule.py']:
        record(PRIOR/name,d/name)
        if name!='system_direction.py':assert digest(BATCH/name)==digest(d/name)
    record(BINARY)
    record(BINARY.parents[2]/'configs/learning_gem5/part1/caches.py',d/'caches.py')
    assert digest(d/'pointer-SH')==digest(BATCH/'firmware/CHASE')
    for f in ['matrices.in.bin','matrices1.in.bin']:
        assert digest(d/f)==digest(BATCH/'upstream/model/input'/f)
    for r in csv_rows(BATCH/'upstream/versions.csv'):
        if (BATCH/r['relative']).is_file():
            assert digest(Path(r['source']))==digest(BATCH/r['relative'])==(int(r['bytes']),r['sha256']),r
            rows.append(dict(source=r['source'],snapshot=r['relative'],bytes=r['bytes'],sha256=r['sha256']))
    table(evidence/'dependencies.csv',rows)
    (evidence/'environment.txt').write_text(platform.platform()+'\n'+platform.python_version()+'\n')
    print('PASS dependencies',len(rows))
if __name__=='__main__':calibration();dependencies()
