from pathlib import Path
import sys,subprocess as sp,csv
R=Path(__file__).resolve().parent
waves=[]
for d in sorted((R/'reviewC').glob('wave-*')):
    if not (d/'status.csv').is_file():continue
    t=next(csv.DictReader((d/'status.csv').open()))
    if t['errors']=='0' and int(t['audited'])==6:waves.append(d.name)
assert len(waves)==32,waves
sp.run([sys.executable,'-Bu','reviewC/merge_audit.py',*waves,'--main-summary','tables/summary.csv','--output','combined'],cwd=R,check=True)
print('Merged',len(waves))
