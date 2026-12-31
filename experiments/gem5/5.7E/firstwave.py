from pathlib import Path
import subprocess,csv,sys
ids=[row['case'] for row in list(csv.DictReader(open('cases.csv')))[:11]]
d=Path('prelim/check11')
waves=[]
for p in Path('reviewE').glob('wave-*/status.csv'):
    if next(csv.DictReader(p.open()))['errors']=='0' and next(csv.DictReader((p.parent/'summary.csv').open()))['case'] in ids:
        waves.append(p.parent.name)
assert len(waves)==len(ids)
subprocess.run([sys.executable,'-Bu','assembleE.py','--partial','--out',str(d)],check=True)
subprocess.run([sys.executable,'-Bu','reviewE/compare_formal.py',*sorted(waves),'--partial','--main',str(d/'windows.csv.gz'),'--summary',str(d/'summary.csv'),'--output','check-first-11'],check=True)
