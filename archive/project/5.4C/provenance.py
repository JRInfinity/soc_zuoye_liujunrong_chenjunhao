"""Verify historical files by rereading, bind provenance to new analysis, leave all originals unchanged."""
from plan import *
from archive_io import digest,now
import difflib,shutil,csv,gzip
from native_support import table,csv_rows
M=PROJECT/'4.2M'
B=PROJECT/'5.4B'
def index():
    rows=[]
    def check(f,tag,expected=None,copy=None):
        size,h=digest(f)
        if expected:assert size==int(expected['bytes']) and h==expected['sha256'],f
        if copy:
            dst=BATCH/'upstream'/copy
            dst.parent.mkdir(exist_ok=True,parents=True)
            if not dst.exists():shutil.copyfile(f,dst)
            assert digest(dst)==(size,h)
        rows.append(dict(role=tag,source=f.relative_to(PROJECT).as_posix() if f.is_relative_to(PROJECT) else f.as_posix(),bytes=size,sha256=h,checked=int(bool(expected)),copy='upstream/'+copy if copy else ''))
    for batch,m in [(OLD,'contents.csv'),(B,'manifest.csv')]:
        path=next((batch/'delivery').glob('*/SHA256SUMS'))
        h,n=path.read_text().split()
        z=path.parent/n
        check(z,'archive',dict(bytes=z.stat().st_size,sha256=h))
        catalog=path.parent/m
        check(catalog,'inventory')
        ref={r['path']:r for r in csv_rows(catalog)}
        for p in ['PROTOCOL.md','README.md','system_direction.py','direction_driver.py','plan.py','summary.csv','attempts.csv','raw_files.csv']:
            check(batch/p,'origin',ref[p],batch.name+'/'+p if p!='raw_files.csv' else None)
        if batch==OLD:
            for p in ('bank_control.py','campaign.py','audit.py','gate_audit.py'):
                check(batch/p,'origin',ref[p],batch.name+'/'+p)
            want={historical(c).relative_to(OLD).as_posix() for c in mains() if historical(c)}
            seen=set()
            for r in csv_rows(OLD/'raw_files.csv'):
                f=OLD/r['path']
                if Path(r['path']).parent.as_posix() in want:
                    check(f,'regression',r)
                    if r['codec']=='gzip':assert digest(f,gzip.open)==(int(r['raw_bytes']),r['raw_sha256'])
                    seen.add(Path(r['path']).parent.as_posix())
            assert seen==want and len(want)==20
        else:
            check(batch/'upstream/calibration_raw.csv','frozen-wait',ref['upstream/calibration_raw.csv'],'calibration_raw.csv')
            for r in csv_rows(B/'upstream_index.csv'):
                if r['purpose'].startswith('calibration'):
                    f=PROJECT/r['path'];check(f,'4.2M',r,'calibration.csv' if f.name=='calibration.csv' else 'original/'+f.name)
    assert (BATCH/'upstream/calibration_raw.csv').read_bytes()==(M/'runs/m-calibration/attempt-01/probe_l1d_coarse.csv').read_bytes()
    check(BINARY,'gem5')
    table(BATCH/'upstream_index.csv',rows)
    print(now(),'checked',len(rows),'history files and binaries, including',len(seen),'runs',sum(x['bytes'] for x in rows),'bytes')
def diffs():
    changes=[];summary=[]
    for path in sorted(BATCH.glob('*.py')):
        old=OLD/path.name
        if not old.exists():old=B/path.name
        a=old.read_text().splitlines(True) if old.exists() else []
        b=path.read_text().splitlines(True)
        changes.extend(difflib.unified_diff(a,b,old.parent.name+'/'+path.name if a else '/dev/null','5.4C/'+path.name))
        summary.append(dict(file=path.name,from_dir=old.parent.name if a else '',before=digest(old)[1] if a else '',after=digest(path)[1],changed=int(a!=b)))
    table(BATCH/'script_diff.csv',summary)
    (BATCH/'experiment.diff').write_text(''.join(changes))
if __name__=='__main__':
    import sys
    if '--diff' not in sys.argv:index()
    diffs()
