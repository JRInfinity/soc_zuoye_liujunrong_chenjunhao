"""New ZIP + CRC + per-file hashes + verification after clean unpack. Logs outside."""
from pathlib import Path
from datetime import datetime
import csv,os,sys,uuid,io,hashlib,zipfile,subprocess,gzip
from verify import h,rows
from archive_io import now
from native_support import table
R=Path(__file__).resolve().parent
def catalog():
    def files(root):
        for p in root.rglob('*'):
            if p.is_file() and '__pycache__' not in p.parts and not p.is_symlink() and p.suffix!='.tmp':yield p
    for p in R.iterdir():
        if p.is_file() and p.suffix in ('.md','.csv','.py','.sh','.diff','.txt','.json','.jsonl','.ps1','.sha256','.time','.log','.gz','.err'): yield p
    for name in ['transfer','freeze','upstream','engineering','inputs','probe_runs','logs','issues','external','ledgers','support']:
        yield from files(R/name)
    for p in files(R/'figures'):
        if 'B_actual' not in p.parts and 'A_actual' not in p.parts:yield p
    for p in files(R/'supplemental'):
        if p.name in ('bank_signals.py','bank_signals.csv.gz','bank_signals_sources.csv','A_verification.txt','README.md'):yield p
    for p in files(R/'stages'):
        if p.suffix=='.csv':yield p
    for p in files(R/'review'):
        if p.parent in {R/'review', R/'review/output'}:yield p
    for u in rows('launches.csv'):
        if u['group']=='probe':continue
        dest=R/u['path']
        for name in ['config.ini','command.txt','launch.json','run.json','receipt.json','status.json','mapping.json','switches.tsv','chain.tsv','probe_schema.json']:
            p=dest/name
            if p.is_file():yield p
        if not int(u['selected']):
            for p in dest.glob('simulation.log*'):yield p
        src=R/'analysis'/u['case']/u['attempt']
        for name in ['audit.json','chain_checks.csv','service_receipt.json','regression.json','trace.json','tiles.csv']:
            p=src/name
            if p.is_file():yield p
    for p in files(R/'jobs'):
        if p.suffix in {'.pid','.start','.exit','.end','.command','.leader','.log'} and p.with_suffix('.exit').exists():yield p
def write():
    dest=R/'delivery'/('receipt-'+datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:5])
    dest.mkdir(parents=True)
    files=sorted(set(catalog()))
    assert all(p.resolve().is_relative_to(R) and p.stat().st_size<150*1024**2 for p in files)
    chi=[]
    zpath=dest/f'{R.name}-light.zip'
    print(now(),zpath,flush=True)
    with zipfile.ZipFile(zpath,'x',allowZip64=True,compression=zipfile.ZIP_DEFLATED,compresslevel=5) as z:
        for p in files:
            rel=p.relative_to(R).as_posix()
            assert '..' not in Path(rel).parts and not p.is_symlink()
            data=p.read_bytes()
            z.writestr(rel,data,compress_type=zipfile.ZIP_STORED if p.suffix=='.gz' else zipfile.ZIP_DEFLATED)
            chi.append(dict(path=rel,bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
        buf=io.StringIO()
        w=csv.DictWriter(buf,['path','bytes','sha256'],lineterminator='\n')
        w.writeheader();w.writerows(chi)
        z.writestr('catalog.csv',buf.getvalue().encode())
    extraction=dest/'clean'
    extraction.mkdir();assert not any(extraction.iterdir())
    with zipfile.ZipFile(zpath) as z:
        assert z.namelist()==[r['path'] for r in chi]+['catalog.csv']
        assert z.testzip() is None
        z.extractall(extraction)
    print(now(),'CRC passed. Entries',len(chi)+1,flush=True)
    with (dest/'offline.log').open('wb') as out:
        rc=subprocess.run([sys.executable,'-I','-B','-u','verify.py'],cwd=extraction,stdout=out,stderr=subprocess.STDOUT)
    print((dest/'offline.log').read_text(),flush=True);rc.check_returncode()
    sha=h(zpath)
    (dest/'zip.sha256').write_text(sha+'  '+zpath.name+'\n')
    rec=dict(batch=R.name,file=zpath.relative_to(R).as_posix(),entries=len(chi)+1,bytes=zpath.stat().st_size,sha256=sha,crc='PASS',all_files='PASS',clean_verify='PASS',log_sha256=h(dest/'offline.log'),time=now())
    table(dest/'package-part01.csv',[rec])
    print((dest/'package-part01.csv').read_text(),flush=True)
if __name__=='__main__':write()
