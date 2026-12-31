"""Fresh per-case execution from immutable arguments. Default validates, never runs."""
from pathlib import Path
import argparse,hashlib,shlex,os,csv,subprocess,sys,datetime,json,uuid,shutil,fcntl
R=Path(__file__).resolve().parent
def now():return datetime.datetime.now().astimezone().isoformat()
def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as src:
        for b in iter(lambda:src.read(4*1024*1024),b''):h.update(b)
    return h.hexdigest()
def rows(path):
    with (R/path).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def copy_deps():
    items=[]
    for row in rows('freeze/files.csv'):
        path=Path(row['path'])
        if path.is_relative_to(R) or path.name=='gem5.opt':continue
        p=R/'external'/('firmware' if path.is_relative_to(Path('build-work').resolve()/R.name) else 'historical')/path.name
        assert digest(path)==row['sha256']
        if not p.exists():p.parent.mkdir(exist_ok=True,parents=True);shutil.copyfile(path,p)
        assert digest(p)==row['sha256']
        items.append(dict(source=str(path),relative=p.relative_to(R).as_posix(),bytes=row['bytes'],sha256=row['sha256']))
    with (R/'external/paths.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,items[0],lineterminator='\n');w.writeheader();w.writerows(items)
    print('External inputs copied and verified',len(items))
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--case',action='append',default=[])
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--gem5-source',type=Path)
    parser.add_argument('--bundle-inputs',action='store_true')
    args=parser.parse_args()
    if args.bundle_inputs:
        assert not (R/'external/paths.csv').exists()
        assert not args.execute and not (R/'catalog.csv').exists()
        return copy_deps()
    files={r['path']:r['sha256'] for r in rows('freeze/files.csv')}
    assert digest(R/'freeze/files.csv')==(R/'freeze/sealed.sha256').read_text().split()[0]
    old=next(Path(p) for p in files if p.endswith('/build/RISCV/gem5.opt'))
    gem5=args.gem5_source.resolve() if args.gem5_source else old.parents[2]
    binary=gem5/'build/RISCV/gem5.opt'
    assert digest(binary)==files[str(old)]
    assert digest(gem5/'configs/learning_gem5/part1/caches.py')==files[str(old.parents[2]/'configs/learning_gem5/part1/caches.py')]
    dep={r['source']:R/r['relative'] for r in rows('external/paths.csv')}
    for k,p in dep.items():assert digest(p)==files[k],p
    origin=next(Path(k).parent for k in files if k.endswith('/PROTOCOL.md'))
    for rel in ['system_direction.py','direction_driver.py','single_schedule.py','single_address_layout.py','schedule.py','address_layout.py','bank_control.py','probe_reference.py','upstream/calibration.csv']:
        assert digest(R/rel)==files[str(origin/rel)],rel
    picks=[r for r in rows('launches.csv') if r['selected']=='1' and r['kind']=='main']
    assert len(picks)==244 and len(args.case)==len(set(args.case))
    if args.execute and not args.case:parser.error('Explicit --case required for execution')
    if args.case:picks=[r for r in picks if r['case'] in args.case];assert len(picks)==len(args.case)
    parent=Path('build-work').resolve()/'soc56-reproduction'
    if args.execute:
        parent.mkdir(exist_ok=True)
        lock=open(parent/'reproduce.lock','a+')
        fcntl.flock(lock,fcntl.LOCK_NB|fcntl.LOCK_EX)
    for item in picks:
        path=R/item['path']/'command.txt'
        assert digest(path)==item['command_sha256']
        argv=shlex.split(path.read_text())
        assert argv[0]==str(old) and argv[2]==str(origin/'system_direction.py') and argv[1].startswith('--outdir=')
        dest=parent/(item['case']+'-'+uuid.uuid4().hex[:12])
        argv[:3]=[str(binary),'--outdir='+str(dest),str(R/'system_direction.py')]
        for k in ['--input','--input-second','--binary','--binary-second','--cpu0-binary','--gem5-source']:
            assert argv.count(k)==1
            i=argv.index(k)+1;argv[i]=str(gem5 if k=='--gem5-source' else dep[argv[i]])
        if not args.execute:continue
        assert shutil.disk_usage(parent).free>2*1024**3
        dest.mkdir()
        env=dict(os.environ,LC_ALL='C',PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=os.pathsep.join([str(R),str(R/'external/historical')]))
        (dest/'command.txt').write_text(shlex.join(argv)+'\n')
        meta=dict(case=item['case'],started=now(),source_sha256=item['command_sha256'],binary_sha256=files[str(old)])
        with (dest/'simulation.log').open('wb') as fp:
            job=subprocess.run(argv,cwd=dest,env=env,stdout=fp,stderr=subprocess.STDOUT)
        meta.update(ended=now(),exit=job.returncode)
        (dest/'repeat.json').write_text(json.dumps(meta,indent=2))
        print(dest,meta,flush=True);job.check_returncode()
    print('PASS checked inputs and commands',len(picks),'executed',int(args.execute)*len(picks))
if __name__=='__main__':main()
