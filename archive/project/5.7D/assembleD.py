"""From first-path native audits to portable post-event integer windows. No simulator invocation."""
from derive57 import *
import assembleC
from collections import Counter
from datetime import datetime
from analysis_plan import base as matchU
import argparse
from pathlib import Path
def collect(out,partial):
    cal=[(int(r['targets']),int(r['wait'])) for r in csv_rows(BATCH/'upstream/calibration.csv')]
    rows=csv_rows(BATCH/'baseline/reference_summary.csv')
    masks=csv_rows(BATCH/'baseline/reference_masks.csv')
    extras=[];newrows=[]
    assert len(rows)==len(masks)==204
    out.mkdir(parents=True,exist_ok=True)
    with gzip.open(out/'windows.csv.gz','xt',encoding='utf-8',newline='',compresslevel=4) as f:
        writer=None
        for c in mains():
            if partial and (not official(c) or not (output(c)/'audit.json').exists()):continue
            u=matchU(c)
            r,mask=score(c,u)
            x,clocks=extract(c,u,r,mask,cal)
            assert len(x)==400
            wk=assembleC.work(c,x,clocks)
            assert r['grants']==sum(z['grants'] for z in x) and r['gate_idle']==sum(z['blocked'] for z in x)
            wc=Counter(z['width'] for z in x);assert set(wc)<={0,4,12,16,20}
            assert sum(w*wc[w]*5 for w in wc)==r['mask0_us']+r['mask1_us']
            wk.update({f'width{w}':wc[w] for w in (0,4,8,12,16,20)})
            wk['width_changes']=sum(a['width']!=b['width'] for a,b in zip(x,x[1:]))
            wk['share0']=r['npu0_share']
            r.update(base_run=os.path.relpath(official(u),BATCH),block_us={'P16':16,'P20':20}.get(c.role,'vary'))
            row=dict(case=c.name,program=c.program,role=c.role,bank=c.bank,group=c.group,seed=c.seed,cpu2_program=c.cpu2_program,origin='D')|r|wk
            assert set(row)==set(rows[0]),set(row)^set(rows[0])
            rows.append(row);newrows.append(row);masks.append(mask)
            print(c.name,r['low_slices'],r['tiles'],r['reason'],sorted(wc.items()),flush=True)
            if writer is None:
                writer=csv.DictWriter(f,fieldnames=x[0].keys(),lineterminator='\n');writer.writeheader()
            writer.writerows(x)
            for z in x:
                extras.append({key:z[key] for key in ['case','slice','mask','P','p_mask','width','quiet','dense','matched','blocked','npu0','npu1','cpu0_state','slots','grants','isp','display','tiles0','tiles1','reads0','targets0','reads2','targets2','S','S0']})
    if not partial:assert len(rows)==280 and len(set(z['case'] for z in rows))==280
    for key,rs in [('summary',rows),('low_masks',masks),('new_summary',newrows),('primary',[r for r in rows if r['group']!='heavy' and r['role'] not in ('P16','P20')]),('heavy',[r for r in rows if r['group']=='heavy']),('window_actions',extras)]:
        if rs:table(out/(key+'.csv'),rs)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--partial',action='store_true');p.add_argument('--out',type=Path,default=Path('tables'))
    a=p.parse_args();assert not a.partial or a.out!=Path('tables')
    collect(a.out,a.partial)
