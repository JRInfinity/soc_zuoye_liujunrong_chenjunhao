"""ZIP64 payload whitelist. Stream check every file, unpack into a new empty directory, run read-only verifier."""
import csv,zipfile,datetime,tempfile,subprocess,sys,os,json,hashlib
from pathlib import Path
from offlineF import sha as digest
R=Path(__file__).resolve().parent
pack=R/'delivery';pack.mkdir(exist_ok=True)
where=Path(tempfile.mkdtemp(dir=pack,prefix='test-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S-')))
print(where,flush=True)
def keep(p):
    q=p.relative_to(R)
    if p.is_symlink() or not p.is_file() or '__pycache__' in q.parts or p.suffix=='.tmp':return False
    top=q.parts[0]
    if top in ('delivery','prelim','archive','baseline'):return False
    if top=='statsF' and 'preview' in q.parts:return False
    if top=='jobs' and (len(q.parts)>2 or q.name.startswith(('package','prepack','compile_report'))):return False
    if top=='runs':
        return p.name in ('system_used.py','receipt.json','status.json','command.txt','pid.json','launch.json','config.ini','mapping.json','run.json','switches.tsv','cpu2_phase.tsv','cpu0_phase.tsv','width_witness.jsonl','probe_schema.json')
    if top=='analysis':return p.name in ('audit.json','regression.json','trace.json','service_receipt.json','credits.csv','execution.csv','requests.csv','segments_100us.csv')
    if top=='reviewF' and p.name in ('windows.csv.gz','audited_decisions.csv','raw_files.json'):return False
    if len(q.parts)==1 and p.suffix in ('.py','.sh'):
        if top in frozen or 'F' in top or top.endswith('_f.py'):return True
        return top in ('audit.py','gate_audit.py','audit_native.py','base_scores.py','native_support.py','service.py','trace_parser.py','recheck.py','system_activity_shadow.py','finalTables.sh','crossFirst.sh','crossMid.sh','crossMid2.sh')
    return True
frozen={line.strip().split(None,1)[1] for line in open('frozen.sha256')}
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
dest=where/'SOC57F-repro.zip'
with index.open('x',newline='',encoding='utf8') as f, zipfile.ZipFile(dest,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
    w=csv.writer(f,lineterminator='\n');w.writerow(['path','bytes','sha256'])
    for i,p in enumerate(data):
        if i%1000==0:print('processed',i,'of',len(data),flush=True)
        n=p.relative_to(R).as_posix();buf=p.read_bytes()
        w.writerow([n,len(buf),hashlib.sha256(buf).hexdigest()])
        z.writestr(n,buf,compress_type=zipfile.ZIP_STORED if n.endswith('.gz') else zipfile.ZIP_DEFLATED)
    f.flush();z.write(index,index.name)
a=(Path.home()/R.name/('unpacked-'+where.name)) if (Path.home()/R.name).is_dir() else where/'unpacked'
a.mkdir(exist_ok=False)
(where/'unpacked.txt').write_text(str(a)+'\n')
assert not list(a.iterdir())
print('written',dest.stat().st_size,len(data),flush=True)
with zipfile.ZipFile(dest) as z:
    assert z.namelist()==[p.relative_to(R).as_posix() for p in data]+['content.csv']
    assert z.testzip() is None and z.read('content.csv')==index.read_bytes()
    for name in z.namelist():assert (a/name).resolve().is_relative_to(a)
    z.extractall(a)
assert len([p for p in a.rglob('*') if p.is_file()])==len(data)+1
with (where/'verify.log').open('x') as f:
    r=subprocess.run([sys.executable,'-I','-B','-X','utf8','verifyF.py'],cwd=a,stdout=f,stderr=subprocess.STDOUT)
print((where/'verify.log').read_text()[-950:],flush=True);r.check_returncode()
assert len([p for p in a.rglob('*') if p.is_file()])==len(data)+1
with (where/'package.csv').open('x',newline='') as f:
    w=csv.writer(f,lineterminator='\n');w.writerow('file bytes entries sha256 manifest_sha256 crc fresh_verify'.split())
    w.writerow([dest.name,dest.stat().st_size,len(data)+1,digest(dest),digest(index),'PASS','PASS'])
print((where/'package.csv').read_text(),flush=True)
