"""Prepare the study's provenance script via minimal edits to the 5.2 version."""
from pathlib import Path
import difflib
p=Path(__file__).resolve().parent
s=(p/'upstream/ledger.py').read_text()
for a,b in [("output(c)/'independent.json'","output(c)/'overlap_full.csv'"),("BATCH/'data/exports'/(c.name+'-'+run.name)","BATCH/'review/cases'/c.name/run.name"),("ROOT/'gem5/configs/", "BINARY.parents[2]/'configs/"),("BATCH/('model/input' if arg.startswith('--input') else 'inputs')/f.name","BATCH/'inputs'/f.name")]:
    assert s.count(a)==1
    s=s.replace(a,b)
(p/'ledger.py').write_text(s)
lines=[]
for file in sorted((p/'upstream').glob('*')):
    if not file.is_file() or file.suffix not in ['.py','.sh']:continue
    new=p/file.name
    if new.exists():
        lines+=difflib.unified_diff(file.read_text().splitlines(True),new.read_text().splitlines(True),'a/'+file.name,'b/'+file.name)
for fn in ['schedule.py','campaign.py','banks.py','results.py']:
    if not (p/'upstream'/fn).exists():
        lines+=difflib.unified_diff([], (p/fn).read_text().splitlines(True),'/dev/null','b/'+fn)
(p/'experiment.diff').write_text(''.join(lines))
print('5.2 to 5.3B source differences',len(lines))
