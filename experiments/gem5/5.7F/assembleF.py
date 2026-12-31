from deriveF import *
from plan import historical as original_dir
import argparse
from collections import Counter
def sumfield(x,k):return sum(r[k] for r in x)
def work(c,x,clocks):
    p,loc=c.program,c.bank
    a=load(output(c)/'audit.json');r=official(c)
    m=load(r/'mapping.json')
    assert Counter((i//8192)%16 for i in m['cpu_pages'])==({i:128 for i in range(8)} if loc=='SP' else {int(loc[-1]):1024})
    if c.group=='dual':
        assert all((i//8192)%16==int(c.cpu2_bank[-1]) for i in m['cpu2_pages'])
        assert sum(t['reads2'] for t in x)>0
        assert sum(int(t['bank2'].split('|')[int(c.cpu2_bank[-1])]) for t in x)*100>=99*sum(t['reads2'] for t in x)
    assert all(((i//8192)%16)==j for j in [0,1] for i in m['npu_pages'][j])
    vals={k:sumfield(x,k) for k in ('work_loads','work_stores','work_IntMult','cpu0_inst','reads0','targets0','cpu0_target_ticks','cpu0_cross_targets','cpu0_cross_ticks')}
    assert vals['work_loads']>0 and vals['reads0']>0
    if p.startswith(('V','D','R')):
        assert vals['work_stores']>0 and abs(vals['work_stores']-vals['work_loads'])<=1
    if c.group=='phase':
        for state in ['compute','stream']:
            pure=[q for q in x if q['cpu0_state']==state]
            assert len(pure)>0 and all(t['work_IntMult' if state=='compute' else 'work_stores']>0 for t in pure)
    useful=vals['work_stores'] if p.startswith(('V','D','R')) else vals['work_loads']
    unit='updates_8B' if p.startswith(('V','D','R')) else 'pointer_steps'
    r0=sum(int(q['other']) for q in csv_rows(output(c)/'service.csv'))
    unit2='updates_8B' if c.cpu2_program.startswith('V') else 'pointer_steps'
    useful2=sumfield(x,'work_cpu2_stores' if unit2=='updates_8B' else 'work_cpu2_loads')
    return dict(case=c.name,unit=unit,useful=useful,unit2=unit2,useful2=useful2,**vals,
         ipc0=vals['cpu0_inst']/40000000,M0_full=1000*vals['reads0']/vals['cpu0_inst'],
         reads0_per_100us=vals['reads0']/400,S0_valid=sum(q['S0']!=NA for q in x),
         S_valid=sum(q['S']!=NA for q in x),P_valid=sum(q['P']!=NA for q in x),
         P_high=sum(q['P']!=NA and q['P']>F(17,20) for q in x),
         P_high_5_399=sum(q['P']!=NA and q['P']>F(17,20) for q in x[4:399]),
         gate_windows=a['gate_windows'],gate_changes=a['changes'],windows_blocked=a['windows_blocked'],
         mapped_reads=vals['reads0']-r0,off_map_reads=r0,
         cpu0_marks=len(clocks[0]),cpu0_max_late_ps=max([d for _,_,d in clocks[0]],default=''),
         started=load(r/'receipt.json')['started'],ended=load(r/'receipt.json')['ended'])

from datetime import datetime
from analysis_plan import base as matchU
import argparse
from pathlib import Path
def collect(out,partial):
    cal=[(int(r['targets']),int(r['wait'])) for r in csv_rows(BATCH/'upstream/calibration.csv')]
    rows=[];masks=[];extras=[]
    metadata={z['input']:z for z in csv_rows(BATCH/'inputs.csv')}
    out.mkdir(parents=True,exist_ok=True)
    with gzip.open(out/'windows.csv.gz','xt',encoding='utf-8',newline='',compresslevel=4) as f:
        writer=None
        for c in mains():
            if partial and not all(official(t) and (output(t)/'audit.json').exists() for t in (c,matchU(c))):continue
            u=matchU(c)
            r,mask=score(c,u)
            x,clocks=extract(c,u,r,mask,cal)
            assert len(x)==400
            wk=work(c,x,clocks)
            wk.update(cpu2_marks=len(clocks[2]),cpu2_max_late_ps=max([d for _,_,d in clocks[2]],default=''),cpu2_mult=sumfield(x,'work_cpu2_IntMult'),cpu2_total_reads=sumfield(x,'reads2'),cpu2_target_count=sumfield(x,'targets2'),cpu2_on_map=sum(int(z['bank2'].split('|')[int(c.cpu2_bank[-1])]) for z in x) if c.group=='dual' else '')
            for i in range(4):
                for z in x:assert z[f'cpu{i}_cycles']==z[f'base_cpu{i}_cycles']==100000
            assert r['grants']==sum(z['grants'] for z in x) and r['gate_idle']==sum(z['blocked'] for z in x)
            wc=Counter(z['width'] for z in x);assert set(wc)<={0,4,12,16,20}
            assert sum(w*wc[w]*5 for w in wc)==r['mask0_us']+r['mask1_us']
            wk.update({f'width{w}':wc[w] for w in (0,4,8,12,16,20)})
            wk['width_changes']=sum(a['width']!=b['width'] for a,b in zip(x,x[1:]))
            wk['share0']=r['npu0_share']
            r.update(base_run=os.path.relpath(official(u),BATCH))
            row=dict(case=c.name,program=c.program,role=c.role,bank=c.bank,group=metadata[c.input]['stratum'],seed=c.seed,cpu2_program=c.cpu2_program,cpu2_bank=c.cpu2_bank,origin='F')|r|wk
            assert not rows or set(row)==set(rows[0])
            rows.append(row);masks.append(mask)
            print(c.name,r['low_slices'],r['tiles'],r['reason'],sorted(wc.items()),flush=True)
            if writer is None:
                writer=csv.DictWriter(f,fieldnames=x[0].keys(),lineterminator='\n');writer.writeheader()
            writer.writerows(x)
            for z in x:
                extras.append({key:z[key] for key in ['case','slice','mask','P','p_mask','width','quiet','dense','matched','blocked','npu0','npu1','cpu0_state','cpu2_state','slots','grants','isp','display','tiles0','tiles1','reads0','targets0','reads2','targets2','S','S0']})
    if not partial:assert len(rows)==144 and len(set(z['case'] for z in rows))==144
    for key,rs in [('summary',rows),('low_masks',masks),('window_actions',extras)]:
        if rs:table(out/(key+'.csv'),rs)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--partial',action='store_true');p.add_argument('--out',type=Path,default=Path('tables'))
    a=p.parse_args();assert not a.partial or a.out!=Path('tables')
    collect(a.out,a.partial)
