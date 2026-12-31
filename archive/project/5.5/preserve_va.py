import pathlib,shutil
from pathlib import Path
s=Path('issues/va-error')
s.mkdir()
for k in ('firmware','inputs/dual-main','frozen_inputs.sha256','unit.json','manifest.csv','pid.json'):
 p=s/k;p.parent.mkdir(exist_ok=True);Path(k).rename(p)
shutil.copy('make_fw.py',s/'make_fw.py')
src=Path('build-work').resolve()/Path.cwd().name/'dual-main'
assert src.read_bytes()==(s/'inputs/dual-main').read_bytes()
src.rename(src.with_name('dual-main-va-error'))
