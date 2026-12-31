"""Build a separate lightweight delivery, then read it and test a fresh extraction."""
import csv,hashlib,zipfile,datetime,tempfile,subprocess,sys,os,io
from pathlib import Path
from verify import digest
R=Path(__file__).resolve().parent
pack=R/'delivery'
pack.mkdir(exist_ok=True)
where=Path(tempfile.mkdtemp(dir=pack,prefix='test-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-')))
print(where,flush=True)
def keep(p):
    q=p.relative_to(R)
    if p.is_symlink() or not p.is_file() or '__pycache__' in q.parts or p.suffix=='.tmp':return False
    if q.parts[0] in ['delivery','prelim']:return False
    if q.parts[0]=='pressure' and len(q.parts)>2 and q.parts[1]!='delivery-full':return False
    if q.parts[0]=='incremental' and q.name.startswith('partial_'):return False
    if q.parts[0]=='engineering' and len(q.parts)>2:return False
    if q.parts[0]=='review' and len(q.parts)>2 and q.parts[1]!='final' and p.name=='windows.csv.gz':return False
    if q.parts[0]=='jobs' and q.name.startswith('package-'):return False
    if q.parts[0]=='runs' and (p.name.endswith('.gz') or p.name in ('citations.bib','config.json') or p.stat().st_size>350000 and p.name!='config.ini'):return False
    if q.parts[0]=='analysis' and p.name in ('segments_100us.csv','paired_100us.csv'):return False
    if q.parts[0]=='review' and q.parts[1] in ('selftest','partial'):return False
    if q.parts[0]=='review' and p.name=='risk_strata.csv':return False
    return True
data=sorted([p for p in R.rglob('*') if keep(p)])
assert all(p.stat().st_size<30_000_000 for p in data)
index=where/'content.csv'
with index.open('w',newline='') as f:
    w=csv.writer(f,lineterminator='\n')
    w.writerow(['path','bytes','sha256'])
    for p in data:w.writerow([p.relative_to(R).as_posix(),p.stat().st_size,digest(p)])
dest=where/'SOC57B-repro.zip'
with zipfile.ZipFile(dest,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
    for p in data:z.write(p,p.relative_to(R).as_posix())
    z.write(index,index.name)
a=where/'unpacked'
a.mkdir()
with zipfile.ZipFile(dest) as z:
    assert len(z.namelist())==len(set(z.namelist()))==len(data)+1
    assert z.testzip() is None and z.read('content.csv')==index.read_bytes()
    for name in z.namelist():assert (a/name).resolve().is_relative_to(a)
    z.extractall(a)
assert len([p for p in a.rglob('*') if p.is_file()])==len(data)+1
for script in ['verify.py','firmware/check_elf.py','verify_incremental.py']:
    with (where/(Path(script).stem+'.log')).open('w') as f:
        r=subprocess.run([sys.executable,'-I','-B',script],cwd=a,stdout=f,stderr=subprocess.STDOUT)
    text=(where/(Path(script).stem+'.log')).read_text();print(text[-650:],flush=True)
    r.check_returncode()
with (where/'package.csv').open('w',newline='') as f:
    w=csv.writer(f,lineterminator='\n');w.writerow('file bytes entries sha256 manifest_sha256 crc fresh_verify'.split())
    w.writerow([dest.name,dest.stat().st_size,len(data)+1,digest(dest),digest(index),'PASS','PASS'])
print((where/'package.csv').read_text())
