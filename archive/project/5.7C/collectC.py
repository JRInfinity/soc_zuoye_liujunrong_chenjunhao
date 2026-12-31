"""Collect only registered course dependencies, no simulator tree."""
from pathlib import Path
from hashlib import sha256
import shutil, csv
R=Path(__file__).resolve().parent
out=R/'evidence/inputs';out.mkdir(exist_ok=True)
rows=[]
for line in (R/'external.sha256').read_text().splitlines():
    h,abs_path=line.split('  ',1);p=Path(abs_path)
    assert p.name in ('gem5.opt','pointer-O','phase-main','check_run.py','caches.py','matrices.in.bin','matrices1.in.bin')
    target=out/p.name
    if p.name!='gem5.opt':
        assert sha256(p.read_bytes()).hexdigest()==h
        if not target.exists():shutil.copyfile(p,target)
        assert sha256(target.read_bytes()).hexdigest()==h
        if p.name=='check_run.py':assert (R/'upstream'/p.name).read_bytes()==p.read_bytes()
        rows.append([p.name,p.stat().st_size,h])
with (R/'evidence/inputs.csv').open('w',newline='') as f:
    w=csv.writer(f,lineterminator='\n');w.writerow(['file','bytes','sha256']);w.writerows(rows)
print('OK',len(rows))
