"""Read original bytes from two approved batches and bind them to their frozen manifests."""
from common import *
import zipfile
frozen()
z=O/'evidence-light.zip'
h=sha(z.read_bytes())
assert h==j(O/'evidence-light.receipt.json')['sha256']=='fa87b5e5359396ab10c7aea039318aa085d5ae6b30942164b280c55029349749'
with zipfile.ZipFile(z) as f:
    manifest={v['path']:v for v in csv.DictReader(io.StringIO(f.read('manifest.csv').decode('utf8')))}
refs=[]
def copy(stage,p):
    r=O if stage=='5.2' else A
    src=r/p; dest=S/stage/p; raw=src.read_bytes()
    fp=sha(raw)
    if stage=='5.2':
        expected=manifest[p]
        assert (len(raw),fp)==(int(expected['bytes']),expected['sha256']),p
        reason='original_archive_manifest'
    else:
        reason='read_only_copy'
        if p in ('calibration.csv','attempts.csv','raw_files.csv'):
            assert norm(src)[2]==next(v['sha256'] for v in records(A/'csv_fingerprints.csv') if v['file']==p)
            reason='prior_normalized_sha256'
    if dest.exists():assert dest.read_bytes()==raw,p
    else:
        dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as f:f.write(raw)
    assert sha(dest.read_bytes())==fp
    refs.append(dict(stage=stage,source=(Path(r.name)/p).as_posix(),copy=dest.relative_to(R).as_posix(),bytes=len(raw),sha256=fp,check=reason))
for path in ['summary.csv','low_masks.csv','attempts.csv','manifest-extra.csv','crosscheck.csv','clock_checks.csv','hardware.csv','csv_fingerprints.csv','run_inputs.csv','inputs/seed_fingerprints.csv','model/mem/cache/cache.cc','model/mem/cache/cache.hh']:
    if path in manifest:copy('5.2',path)
for t in getrows():
    for name in ('config.ini','run.json','command.txt','receipt.json','mapping.json','switches.tsv','probe_schema.json'):
        copy('5.2',t['run']+'/'+name)
    for name in ('segments_100us.csv','paired_100us.csv','independent.json','audit.json'):
        copy('5.2',str(segpath(t).parent.relative_to(M)/name))
for name in ['calibration.csv','target_calibration.json','csv_fingerprints.csv','attempts.csv','calibrate.py','runs/m-calibration/attempt-01/probe_l1d_coarse.csv','runs/m-calibration/attempt-01/run.json','runs/m-calibration/attempt-01/config.ini','runs/m-calibration/attempt-01/command.txt','runs/m-calibration/attempt-01/switches.tsv','runs/m-calibration/attempt-01/receipt.json']:
    copy('4.2M',name)
write(S/'provenance.csv',refs)
print('frozen protocol, 5.2 archive SHA256',h)
print('source files',len(refs),'bytes',sum(r['bytes'] for r in refs),Counter(t['kind'] for t in getrows()))
print('control mix',Counter((t['hz'],t['kind'],t['mode']=='cpu-only') for t in getrows()))
