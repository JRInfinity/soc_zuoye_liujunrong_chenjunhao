#!/usr/bin/env python3
"""Independent integer re-count of the figure inputs and SVG structure."""
import csv, json, xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
P=Path(__file__).resolve().parent
def rows(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
w=rows(P.parent/'tables/windows.csv'); risk=rows(P/'input_risk_counts.csv'); events=rows(P/'misclassification_events.csv')
group=defaultdict(lambda:[0,0,0,0,0]); cases=defaultdict(dict)
for r in w:
    i=int(r['idx']); c=r['case']; assert i not in cases[c];cases[c][i]=r
    if i<400:
        z=group[r['input']];z[0]+=1
        if r['score']!='NA':
            z[1]+=1;z[2]+=int(r['next_y'])
            if int(r['alarm']):z[3]+=1;z[4]+=int(r['next_y'])
assert len(cases)==42 and len(w)==16800 and len(risk)==len(group)
for r in risk:
    assert group[r['input']]==[int(r[k]) for k in ('all_predictable','eligible','next_low','alarms','alarm_next_low')]
for e in events:
    r=cases[e['case']][int(e['idx'])];n=cases[e['case']][int(e['idx'])+1]
    assert e['y']==r['y']=='0' and e['next_y']==n['y']
    assert (e['type']=='first_entry_miss' and e['next_y']=='1' and e['alarm']=='0') or (e['type']=='false_alarm_no_low' and e['next_y']=='0' and e['alarm']=='1')
    candidates=[q for q in w if int(q['idx'])<400 and q['score']!='NA' and q['y']=='0' and ((e['type']=='first_entry_miss' and q['next_y']=='1' and q['alarm']=='0') or (e['type']=='false_alarm_no_low' and q['next_y']=='0' and q['alarm']=='1'))]
    assert (int(e['idx']),e['case'])==min((int(q['idx']),q['case']) for q in candidates)
for f in ('per_core_scatter.svg','input_risk.svg','misclassification_timeline.svg'):
    root=ET.parse(P/f).getroot();assert root.tag=='{http://www.w3.org/2000/svg}svg'
result={'rows':len(w),'cases':len(cases),'risk_inputs':len(group),'events':len(events),'checks':['risk numerator and denominator recounted','same case next window verified','deterministic earliest ROI example verified','SVG XML parsed']}
(P/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps(result,ensure_ascii=False))
