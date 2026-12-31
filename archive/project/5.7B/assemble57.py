from derive57 import *
from plan import historical as original_dir
import argparse
from collections import Counter
def sumfield(x,k):return sum(r[k] for r in x)
def work(c,x,clocks):
    p,loc=c.input.split('-')
    a=load(output(c)/'audit.json');r=official(c)
    m=load(r/'mapping.json')
    old=load(original_dir(c)/'mapping.json')
    assert m==old
    assert all(((i//8192)%16)==int(loc[-1]) for i in m['cpu_pages'])
    assert all(((i//8192)%16)==j for j in [0,1] for i in m['npu_pages'][j])
    vals={k:sumfield(x,k) for k in ('work_loads','work_stores','work_IntMult','cpu0_inst','reads0','targets0','cpu0_target_ticks','cpu0_cross_targets','cpu0_cross_ticks')}
    assert vals['work_loads']>0 and vals['reads0']>0
    if p in ('STREAM','PHASE'):
        assert vals['work_stores']>0 and abs(vals['work_stores']-vals['work_loads'])<=1
    if p=='PHASE':
        for state in ['compute','stream']:
            pure=[q for q in x if q['cpu0_state']==state]
            assert len(pure)>=120 and all(t['work_IntMult' if state=='compute' else 'work_stores']>0 for t in pure)
    useful=vals['work_stores'] if p in ('STREAM','PHASE') else vals['work_loads']
    unit='updates_8B' if p in ('STREAM','PHASE') else 'pointer_steps'
    r0=sum(int(q['other']) for q in csv_rows(output(c)/'service.csv'))
    return dict(case=c.name,unit=unit,useful=useful,**vals,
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
    rows=[];allx=[];works=[];masks=[];regr=[];ph=[]
    cs={c.name:c for c in mains()}
    cal=[(int(r['targets']),int(r['wait'])) for r in csv_rows(BATCH/'upstream/calibration.csv')]
    out=BATCH/('prelim' if partial else 'tables');out.mkdir(exist_ok=True)
    for c in cs.values():
        base=cs[c.base_case]
        if partial and not all(official(h) and (output(h)/'audit.json').exists() for h in [c,base]):continue
        row,mask=score(c,base)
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
        rows.append(dict(case=c.name,program=c.input.split('-')[0],role=c.role,bank=c.input[-2:])|row|wk)
        works.append(wk);masks.append(mask);allx.extend(x)
        for state in sorted({q['cpu0_state'] for q in x}):
            u=[q for q in x if q['cpu0_state']==state]
            ph.append(dict(case=c.name,state=state,n=len(u),low=sum(q['mask']!='0' for q in u),low0=sum(int(q['mask'],16)&1 for q in u),
               **{k:sumfield(u,k) for k in ('reads0','targets0','cpu0_inst','base_cpu0_inst','work_loads','work_stores','work_IntMult','gate','width','blocked','npu0','npu1','tiles0','tiles1')},
               **{f'width{w}':sum(q['width']==w for q in u) for w in (0,4,8,12)},missing_S0=sum(q['S0']==NA for q in u)))
    if not partial:assert len(rows)==80 and len(allx)==32000 and len(regr)==30
    for name,res in [('summary',rows),('work',works),('low_masks',masks),('phase',ph),('regression',regr)]:
        table(out/(name+'.csv'),res)
    with open((out if partial else BATCH)/'windows.csv.gz','wb') as raw,gzip.GzipFile(fileobj=raw,filename='',mode='wb',mtime=0,compresslevel=5) as zipped,io.TextIOWrapper(zipped,encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=allx[0],lineterminator='\n')
        w.writeheader();w.writerows(allx)
    pairs=[]
    for i in range(0,min(len(rows),30),3):
        if len(rows)-i<3:break
        u,f,p=rows[i:i+3];both=f['pass40'] and p['pass40']
        if f['input']!=p['input'] or u['role']!='U':continue
        assert f['base_case']==p['base_case']==u['case']
        cat={ (1,1):'not_required',(1,0):'lost',(0,1):'rescued',(0,0):'insufficient'}[f['pass40'],p['pass40']]
        d={k:p[k]-f[k] for k in ('low0','npu0_tiles','npu1_tiles','npu0_requests','npu1_requests','useful','work_IntMult')}
        pairs.append(dict(input=u['input'],classification=cat,F_pass=f['pass40'],P_pass=p['pass40'],
              F_low=f['low_slices'],P_low=p['low_slices'],F_low0=f['low0'],P_low0=p['low0'],
              F_tiles=f['tiles'],P_tiles=p['tiles'],common_delta=p['tiles']-f['tiles'] if both else NA,
              common_pct=(p['tiles']/f['tiles']-1)*100 if both else NA,
              F_useful_ratio=f['useful']/u['useful'],P_useful_ratio=p['useful']/u['useful'],
              F_mul_ratio=f['work_IntMult']/u['work_IntMult'] if u['work_IntMult'] else NA,
              P_mul_ratio=p['work_IntMult']/u['work_IntMult'] if u['work_IntMult'] else NA,
              **{'delta_'+k:v for k,v in d.items() if k not in ('npu0_tiles','npu1_tiles')},
              **{f'delta_cpu{i}_pp':100*(p[f'cpu{i}_ratio']-f[f'cpu{i}_ratio']) for i in range(4)}))
    table(out/'comparison.csv',pairs)
if __name__=='__main__':main('--partial' in sys.argv)
