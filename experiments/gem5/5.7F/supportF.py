from offlineF import *
from compareF import write
import shutil
os.chdir(ROOT)
dst=Path('supportF')
dst.mkdir(exist_ok=True)
out=[]
def keep(p,q,role,expected=None):
    p=Path(p);q=Path(q);q.parent.mkdir(exist_ok=True,parents=True)
    h=sha(p)
    if expected:assert h==expected
    if not q.exists():shutil.copyfile(p,q)
    assert sha(q)==h
    out.append(dict(role=role,source=str(p),package=str(q),bytes=p.stat().st_size,sha256=h))
for line in open('external.sha256'):
    h,n=line.strip().split(None,1)
    if not n.endswith('gem5.opt'):keep(n,dst/Path(n).name,'input',h)
for a,b in [('5.7C','reviewC'),('5.7E','reviewE')]:
    for p in sorted((ROOT.parent/a/b).glob('*.py')):keep(p,dst/b/p.name,'historical_reader')
p=ROOT.parent/'5.5'
for name in ('build.sh','epoch_patch.py','frozen_inputs.sha256'):keep(p/name,dst/'build'/name,'build_reference')
for name in ('obs_model','bank_control','activity_control_e','activity_driver_e','direction_driver','activity_control_d','activity_driver_d','activity_control','activity_driver','probe_reference'):
    p=ROOT.parent/'5.7E'/(name+'.py')
    if p.is_file():keep(p,Path(p.name),'unchanged_driver')
write(Path('inventory/support.csv'),out)
print('Support verified',len(out))
