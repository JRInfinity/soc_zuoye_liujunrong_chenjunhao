"""ZIP64 payload whitelist. Stream check every file, unpack into a new empty directory, run read-only verifier."""
import csv,zipfile,datetime,tempfile,subprocess,sys,os,json,hashlib
from pathlib import Path
from verifyC import digest
R=Path(__file__).resolve().parent
pack=R/'delivery';pack.mkdir(exist_ok=True)
where=Path(tempfile.mkdtemp(dir=pack,prefix='test-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-')))
print(where,flush=True)
def keep(p):
    q=p.relative_to(R)
    if p.is_symlink() or not p.is_file() or '__pycache__' in q.parts or p.suffix=='.tmp':return False
    top=q.parts[0]
    if top in ['delivery','prelim','designC']:return False
    if top=='jobs' and (q.name.startswith('package') or q.name.startswith('prepack')):return False
    if top=='runs' and (p.name.endswith('.gz') or p.name in ('citations.bib','config.json','simulation.log','openings.jsonl','edges.jsonl','activity_edges.jsonl','switch_control.jsonl','bank_decisions.jsonl','first_block.jsonl','first_release.jsonl') or p.stat().st_size>350000):return False
    if top=='analysis' and p.name not in ('audit.json','trace.json','service_receipt.json','credits.csv','execution.csv','requests.csv'):return False
    if top=='chainC' and 'reports' in q.parts and len(q.parts)>4 and p.name not in ('bank_distribution.csv','stages.csv','exception.txt'):return False
    if top=='statsC' and p.name=='per_window.csv':return False
    if top=='traceC' and p.name in ('attempts.csv','raw_files.csv'):return False
    if top=='reviewC' and len(q.parts)>=4 and p.name in ('windows.csv.gz','audited_decisions.csv','raw_files.json'):return False
    return True
data=[]
for here,dirs,fs in os.walk(R):
    dirs[:]=[d for d in dirs if d not in ('__pycache__','delivery','prelim')]
    for f in fs:
        p=Path(here)/f
        if keep(p):data.append(p)
data.sort()
assert len({p.relative_to(R).as_posix().lower() for p in data})==len(data)
assert all(p.stat().st_size<240_000_000 for p in data)
index=where/'content.csv'
dest=where/'SOC57C-repro.zip'
with index.open('x',newline='',encoding='utf8') as f, zipfile.ZipFile(dest,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
    w=csv.writer(f,lineterminator='\n');w.writerow(['path','bytes','sha256'])
    for p in data:
        n=p.relative_to(R).as_posix();buf=p.read_bytes()
        w.writerow([n,len(buf),hashlib.sha256(buf).hexdigest()])
        z.writestr(n,buf,compress_type=zipfile.ZIP_STORED if n.endswith('.gz') else zipfile.ZIP_DEFLATED)
    f.flush();z.write(index,index.name)
a=where/'unpacked';a.mkdir()
assert not list(a.iterdir())
print('written',dest.stat().st_size,len(data),flush=True)
with zipfile.ZipFile(dest) as z:
    assert z.namelist()==[p.relative_to(R).as_posix() for p in data]+['content.csv']
    assert z.testzip() is None and z.read('content.csv')==index.read_bytes()
    for name in z.namelist():assert (a/name).resolve().is_relative_to(a)
    z.extractall(a)
assert len([p for p in a.rglob('*') if p.is_file()])==len(data)+1
with (where/'verify.log').open('x') as f:
    r=subprocess.run([sys.executable,'-I','-B','-X','utf8','verifyC.py'],cwd=a,stdout=f,stderr=subprocess.STDOUT)
print((where/'verify.log').read_text()[-950:],flush=True);r.check_returncode()
assert len([p for p in a.rglob('*') if p.is_file()])==len(data)+1
with (where/'package.csv').open('x',newline='') as f:
    w=csv.writer(f,lineterminator='\n');w.writerow('file bytes entries sha256 manifest_sha256 crc fresh_verify'.split())
    w.writerow([dest.name,dest.stat().st_size,len(data)+1,digest(dest),digest(index),'PASS','PASS'])
print((where/'package.csv').read_text(),flush=True)
