"""Maintainer-only. Recheck, seal a review copy, unpack and run its independent verifier."""
import stat
import zipfile
from datetime import datetime,timezone,timedelta
from verify import *
OMIT={MANIFEST,'preview-temp.png'}
SUFFIX={'.csv','.md','.txt','.svg','.png','.py','.S','.cc','.hh','.cjs','.json','.patch','.diff','.html','.css','.js','.sh'}
def enumerate_files():
    m={}
    for p in sorted(ROOT.rglob('*')):
        name=p.relative_to(ROOT).as_posix()
        if not p.is_file() or name in OMIT or '__pycache__' in p.parts:continue
        safe_path(ROOT,name)
        require(p.suffix in SUFFIX and not name.startswith('.') and p.stat().st_size<80*1024**2,'review file before including',name)
        m[name]=digest(p)
    return m

def run_verifier(root):
    result=subprocess.run([sys.executable,'-X','utf8','-B','verify.py'],cwd=root,encoding='utf8',capture_output=True,
                          env={**os.environ,'PYTHONUTF8':'1','PYTHONIOENCODING':'utf-8'})
    if result.returncode:raise RuntimeError(result.stdout+result.stderr)
    return result.stdout

def build(preview=False):
    require((ROOT/'data/41/csv_fingerprints.csv').is_file())
    files=enumerate_files()
    check_static(ROOT,files)
    if preview:
        with TemporaryDirectory(prefix='soc-prepack-') as wd:
            temp=Path(wd)
            for name in files:
                p=safe_path(temp,name)
                p.parent.mkdir(exist_ok=True,parents=True)
                shutil.copyfile(ROOT/name,p)
            (temp/MANIFEST).write_bytes(''.join(f'{h}  {n}\n' for n,h in sorted(files.items())).encode())
            print(run_verifier(temp))
        return
    (ROOT/MANIFEST).write_bytes(''.join(f'{h}  {n}\n' for n,h in sorted(files.items())).encode())
    checked=run_verifier(ROOT)
    print(checked)
    files[MANIFEST]=digest(ROOT/MANIFEST)
    title='SoC-4.1-4.4-实验复核'
    t=datetime.now(timezone(timedelta(hours=8)))
    out=ROOT.parent/(title+t.strftime('-%Y%m%d-%H%M%S')+'.zip')
    with zipfile.ZipFile(out,mode='x',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for n in sorted(files):z.write(ROOT/n,title+'/'+n)
    with TemporaryDirectory(prefix='soc-zipcheck-') as wd:
        temp=Path(wd)
        with zipfile.ZipFile(out) as z:
            require(z.testzip() is None)
            require(z.namelist()==[title+'/'+n for n in sorted(files)])
            for item in z.infolist():
                target=safe_path(temp,item.filename)
                require(not target.exists() and not stat.S_ISLNK(item.external_attr>>16))
                z.extract(item,path=temp)
                require(digest(target)==files[target.relative_to(temp/title).as_posix()])
        unpacked=run_verifier(temp/title)
        require(unpacked==checked)
    report=f'{digest(out)}  {out.name}\n\n'+f'Manifest {files[MANIFEST]}\nChecked {len(files)} files, {out.stat().st_size} bytes.\n'+t.isoformat()+'\n'+unpacked
    out.with_suffix('.sha256.txt').write_bytes(report.encode())
    print('Verified clean extraction',out,len(files),out.stat().st_size,digest(out))
if __name__=='__main__':build('--check-only' in sys.argv)
