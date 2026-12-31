"""Standalone teaching page with actual paired 100 us readings. No network or dependencies."""
import json
from pathlib import Path
from charts import read,B
def render():
    rows=read('summary.csv')
    raw={}
    for s in rows:
        name=s['case']
        if s['mode']=='cpu-only':continue
        a=read('analysis/'+name+'/'+Path(s['run']).name+'/paired_100us.csv')
        raw[name]=[[float(r['cpu%d_ratio'%i]) for i in range(4)]+[int(r['mask'],16)]+[int(r[k]) for k in ('npu0','npu1','slots','grants','blocked','isp_loss','display_loss')] for r in a]
    body=(B/'page.template.html').read_text(encoding='utf-8')
    body=body.replace('/*DATA*/',json.dumps({'scores':[s for s in rows if s['case'] in raw],'trace':raw},separators=(',',':')))
    (B/'explore.html').write_text(body,encoding='utf-8')
if __name__=='__main__':render()
