"""Offline, runs with Python 3.10 standard library. Only writes to an auto-created temporary directory."""
from common import *
import subprocess,re,tempfile,shutil,platform
def links():
    n=0
    for path in (R/'README.md',R/'REPORT.md'):
        for href in re.findall(r'\]\(([^)]+)\)',path.read_text(encoding='utf8')):
            v=(R/href).resolve()
            assert v.is_relative_to(R) and v.is_file(),href
            n+=1
    return n
def run():
    if not __debug__:raise RuntimeError('Do not use optimized Python, assertions are required')
    frozen()
    print('SOC53A offline',platform.python_version(),flush=True)
    if (R/'manifest.csv').exists():
        m=records(R/'manifest.csv')
        assert len({v['path'] for v in m})==len(m)
        for r in m:
            p=R/r['path']
            assert p.resolve().is_relative_to(R) and not p.is_symlink()
            b=p.read_bytes()
            assert len(b)==int(r['bytes']) and sha(b)==r['sha256'],p
        print('PASS manifest entries',len(m))
    if (R/'fingerprints.csv').exists():
        for r in records(R/'fingerprints.csv'):
            assert norm(R/r['file'])==(int(r['rows']),int(r['cols']),r['sha256']),r
        print('PASS normalized CSV fingerprints')
    from prepare import choose,score
    from study import run as main,above,below
    assert score(0,0,2) is None and choose([None]*4,[0]*4)==(None,None)
    assert choose([F(9),F(1),F(1),F(3)],[31,32,32,0])==(F(1),1)
    assert above([F(112,100),F(1121,1000),None],112)==[0,1,None]
    assert below([F(1),F(1),None,F(1),F(105,100)],105)==[1,2,0,1,0]
    assert below([F(1)]*401,105)[-1]==1
    print('PASS threshold equality, abstention, ties, history reset, navigation links',links())
    subprocess.run([sys.executable,'-B',str(R/'evidence/verify_calibration.py'),'--portable'],check=True)
    from checks import run as check
    import explorer
    with tempfile.TemporaryDirectory(prefix='.verify_',dir=R) as folder:
        dest=Path(folder)/'tables';dest.mkdir()
        main(dest);check(dest);explorer.build(dest)
        assert {p.name for p in dest.iterdir()}=={p.name for p in T.iterdir() if p.is_file()}
        for f in dest.iterdir():
            assert f.read_bytes()==(T/f.name).read_bytes(),f
        print('PASS all recomputed tables and explorer',len(list(dest.iterdir())))
        fg=dest.parent/'figures';fg.mkdir()
        for script in ['make_figures.py','verify_figures.py']:
            shutil.copyfile(R/'figures'/script,fg/script)
            subprocess.run([sys.executable,'-B',str(fg/script)],check=True)
        for f in fg.iterdir():
            assert f.read_bytes().replace(b'\r\n',b'\n')==(R/'figures'/f.name).read_bytes().replace(b'\r\n',b'\n'),f
        print('PASS all figures recomputed, verified legends and sample counts')
    print('PASS SOC53A | 42 fixed + 12 U + 1 calibration | 0 new gem5')
if __name__=='__main__':run()
