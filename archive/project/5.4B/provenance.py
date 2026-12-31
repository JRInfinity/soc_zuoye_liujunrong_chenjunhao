"""Produce a local rebuild index and project-specific differences without editing upstream."""
from plan import *
import difflib,csv,hashlib,json,sys,shutil
from archive_io import digest
from native_support import table
from run import official
def make():
    dst=BATCH/'upstream';dst.mkdir(exist_ok=True)
    files=[]
    def record(p,note,copy=False):
        n,h=digest(p);target=''
        if copy:
            dest=dst/p.parent.name/p.name
            dest.parent.mkdir(exist_ok=True)
            if not dest.exists():shutil.copyfile(p,dest)
            assert digest(dest)==(n,h)
            target=dest.relative_to(BATCH).as_posix()
        files.append(dict(purpose=note,path=p.relative_to(PROJECT).as_posix() if p.is_relative_to(PROJECT) else str(p),bytes=n,sha256=h,copy=target))
    record(BINARY,'gem5')
    for c in bases():
        p=historical(c)
        receipt=json.loads((p/'receipt.json').read_text())
        for f in ('command.txt','run.json','config.ini','mapping.json','switches.tsv','receipt.json'):
            record(p/f,'reference-'+c.ref)
        for f in ('stats.txt','probe.jsonl'):
            item=next(x for x in receipt['raw'] if x['raw_file']==f)
            record(p/item['file'],'reference-'+c.ref)
        record(OLD/'analysis'/c.ref/p.name/'segments_100us.csv','reference-'+c.ref)
    for f in ('summary.csv','low_masks.csv','attempts.csv','run_inputs.csv','REPORT.md','build.sh'):
        record(OLD/f,'source52',True)
    for f in ['PROTOCOL.md','PROTOCOL.sha256','prepare.py','common.py']:
        record(SA/f,'source53a',True)
    record(SA/'tables/windows.csv','validation')
    for f in ['calibrate.py','target_calibration.json','calibration.csv']:
        record(CAL/f,'calibration',True)
    for f in ['command.txt','run.json','receipt.json','config.ini','probe_l1d_coarse.csv']:
        p=CAL/'runs/m-calibration/attempt-01'/f;record(p,'calibration-data')
        dst2=dst/'calibration-attempt';dst2.mkdir(exist_ok=True)
        if not (dst2/f).exists():shutil.copyfile(p,dst2/f)
        assert digest(p)==digest(dst2/f)
    versions={'system_direction.py':'system_direction.py','direction_driver.py':'direction_driver.py','plan.py':'plan.py',
              'campaign.py':'campaign.py','audit.py':'audit.py','run.py':'run.py','base_scores.py':'scores.py'}
    patch=[]
    for f,name in versions.items():
        record(OLD/name,'source52',True)
        patch.extend(difflib.unified_diff((OLD/name).read_text().splitlines(keepends=True),(BATCH/f).read_text().splitlines(keepends=True),
            '5.2/'+name,'5.4B/'+f,n=3))
    (BATCH/'experiment.diff').write_text(''.join(patch),encoding='utf8')
    for name in ['probe_reference.py','address_layout.py','schedule.py','native_support.py','archive_io.py','audit_native.py','engineering/parse_trace.py']:
        record(OLD/name,'verbatim')
        assert digest(OLD/name)==digest(BATCH/name)
    for f in sorted((BATCH/'model').rglob('*')):
        if f.is_file():
            source=OLD/f.relative_to(BATCH);assert digest(f)==digest(source)
            record(source,'compiled-source-copy')
    table(BATCH/'upstream_index.csv',files)
    print('read-only inputs',len(files),'code diff lines',len(patch))
if __name__=='__main__':make()
