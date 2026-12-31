"""Read-only consistency check for archive filters and source anchors before final packaging."""
from pathlib import Path
import os,hashlib,csv
R=Path(__file__).resolve().parent
src=(R/'archiveD.py').read_text(encoding='utf8')
exec(src[src.index('def keep'):src.index('data=[]')])
needed=set()
for sig in ('firmware.sha256','baseline/proof.sha256','regress.sha256','frozen.sha256','regress.pass'):
    for row in (R/sig).read_text().splitlines():
        f=row.split(None,1)[1]
        assert (R/f).is_file() and keep(R/f),f
        needed.add(f)
print('Exact manifest anchors kept',len(needed))
for path in ['assembly','comparison','statsD','reviewD','checkD','runs','pressureD','tables','baseline','jobs','upstream','analysis']:
    a=R/path
    if not a.is_dir():continue
    names=[x for x in a.rglob('*') if keep(x)]
    print(a.name,len(names),sum(x.stat().st_size for x in names))
from offlineD import *
for z in read('references.csv'):
    p=R/'baseline'/'proof'/z['case']
    for key in ('receipt.json','command.txt','mapping.json','config.ini','run.json'):
        assert (p/key).exists()
print('PASS light archive paths')
