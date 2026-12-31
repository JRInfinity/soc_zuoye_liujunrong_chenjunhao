"""Second calculation for the explanatory exact-P phase slice, independent review input."""
import gzip,csv,json,xml.etree.ElementTree as ET
from pathlib import Path
from fractions import Fraction as F
from collections import defaultdict
from itertools import groupby
from bisect import bisect_left,bisect_right
R=Path(__file__).resolve().parent
for p in [R/'figures/impact.svg',R/'figures/out/risk.svg',R/'figures/out/signals.svg']:
    root=ET.parse(p).getroot()
    assert root.tag.endswith('svg') and 'NaN' not in p.read_text()
with gzip.open(R/'review/windows.csv.gz','rt') as f: data={k:list(g) for k,g in groupby(csv.DictReader(f),key=lambda a:a['case']) if k.endswith('-F40')}
checked=0
for z in csv.DictReader((R/'tables/same_phase.csv').open()):
    s={'reads0':'cpu0_reads'}.get(z['signal'],z['signal'])
    groups=defaultdict(lambda:[[],[]])
    rows=data[z['case']];bit=1 if z['target']=='new0' else 15
    for j in range(4,399):
        x=rows[j]
        if int(x['mask'])&bit or x['P']=='NA' or 20*F(x['P'])<=17 or x[s]=='NA':continue
        k=tuple(x[name] for name in ('P','cpu0_state','cpu1_state','cpu3_state'))
        groups[k][int(bool(int(rows[j+1]['mask'])&bit))].append(F(x[s]))
    num=den=tied=0
    for a,b in groups.values():
        den+=len(a)*len(b);a.sort()
        num+=sum(bisect_left(a,x)+bisect_right(a,x) for x in b)
        tied+=sum(bisect_right(a,x)-bisect_left(a,x) for x in b)
    assert (num,den,tied)==tuple(int(z[k]) for k in ('score_x2','pos_neg_pairs','tied'))
    checked+=1
assert checked==80
print('PASS additional within-phase rank cells',checked,'SVG XML trees',3)
