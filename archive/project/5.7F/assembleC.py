from derive57 import *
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
        assert all((i//8192)%16==1 for i in m['cpu2_pages'])
        assert sum(t['reads2'] for t in x)>0
        assert sum(int(t['bank2'].split('|')[1]) for t in x)*100>=99*sum(t['reads2'] for t in x)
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
def main(partial=False):
    rows=[];works=[];masks=[];regr=[];ph=[]
    path=BATCH/('prelim' if partial else 'tables');path.mkdir(exist_ok=True)
    fw=gzip.open(path/'windows.csv.gz','wt',encoding='utf-8',newline='',compresslevel=4)
    writer=None
    cs={c.name:c for c in mains()}
    cal=[(int(r['targets']),int(r['wait'])) for r in csv_rows(BATCH/'upstream/calibration.csv')]
    out=BATCH/('prelim' if partial else 'tables');out.mkdir(exist_ok=True)
    completed={h.name for h in cs.values() if not partial or (official(h) and (output(h)/'audit.json').exists())}
    for c in cs.values():
        base=cs[c.base_case]
        if partial and not all(h.name in completed for h in cs.values() if h.input==c.input): continue
        row,mask=score(c,base)
        row["phase_us"]=500 # background CPU1,3; CPU0 intervals are separate in inputs.csv
        x,clocks=extract(c,base,row,mask,cal)
        wk=work(c,x,clocks)
        assert row['grants']==sumfield(x,'grants')
        assert row['gate_idle']==sumfield(x,'blocked')
        if c.role in ('U','P40','F40'):assert sumfield(x,'gate')==(wk['P_high_5_399'] if c.role=='P40' and wk['P_valid']==396 else 0) or (c.role=='P40' and wk['P_valid']<396)
        wc=Counter(z['width'] for z in x)
        assert 5*sumfield(x,'width')==row['mask0_us']+row['mask1_us']
        wk.update({f'width{w}':wc[w] for w in (0,4,8,12)})
        wk['width_changes']=sum(a['width']!=b['width'] for a,b in zip(x,x[1:]))
        wk['share0']=row['npu0_tiles']/row['tiles'] if row['tiles'] else NA
        print(c.name,row['low_slices'],row['tiles'],wk['gate_windows'],wk['P_valid'],row['reason'],flush=True)
        if (output(c)/'regression.json').is_file():
            z=load(output(c)/'regression.json');z['reference']=Path(z['reference']).parent.name
            regr.append(z)
        rows.append(dict(case=c.name,program=c.program,role=c.role,bank=c.bank,group=c.group,seed=c.seed,cpu2_program=c.cpu2_program)|row|wk)
        works.append(wk);masks.append(mask)
        if writer is None:
            writer=csv.DictWriter(fw,fieldnames=x[0].keys(),lineterminator='\n');writer.writeheader()
        writer.writerows(x)
        for state in sorted({q['cpu0_state'] for q in x}):
            u=[q for q in x if q['cpu0_state']==state]
            ph.append(dict(case=c.name,state=state,n=len(u),low=sum(q['mask']!='0' for q in u),low0=sum(int(q['mask'],16)&1 for q in u),
               **{k:sumfield(u,k) for k in ('reads0','targets0','cpu0_inst','base_cpu0_inst','work_loads','work_stores','work_IntMult','gate','width','blocked','npu0','npu1','tiles0','tiles1')},
               **{f'width{w}':sum(q['width']==w for q in u) for w in (0,4,8,12)},missing_S0=sum(q['S0']==NA for q in u)))
    fw.close()
    if not partial:assert len(rows)==192 and not regr
    for name,res in [('summary',rows),('work',works),('low_masks',masks),('phase',ph)]:
        table(out/(name+'.csv'),res)
if __name__=='__main__':main('--partial' in sys.argv)
