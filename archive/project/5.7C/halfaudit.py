from pathlib import Path
import sys,subprocess as sp,csv
R=Path(__file__).resolve().parent
waves=[]
wanted={z['input'] for z in csv.DictReader(open('prelim/summary.csv'))}
for d in sorted((R/'reviewC').glob('wave-*')):
    if not (d/'status.csv').is_file():continue
    t=next(csv.DictReader((d/'status.csv').open()))
    if t['errors']=='0' and int(t['audited'])==6 and next(csv.DictReader((d/'summary.csv').open()))['input'] in wanted:waves.append(d.name)
assert len(waves)==len(wanted)
sp.run([sys.executable,'-Bu','reviewC/merge_audit.py',*waves,'--partial','--main-summary','prelim/summary.csv','--output','combined-half'],check=True)
sp.run([sys.executable,'-Bu','reviewC/crosscheck.py','--partial','prelim/windows.csv.gz','--output','crosscheck-half'],check=True)
sp.run([sys.executable,'-IB','offlineC/check_tables.py','--partial','--quiet','--read-only'],check=True)
