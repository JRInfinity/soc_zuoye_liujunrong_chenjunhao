from results import *
from collections import Counter
from statistics import median
import gzip,hashlib,os
from archive_io import digest
checks_dir=BATCH/'review/output'
def cross(c,r,low,arr):
    dst=checks_dir/c.name/official(c).name
    dst=(BATCH/'review'/load(dst/'audit.json')['window_table']).parent
    q=csv_rows(dst/'summary.csv')[0]
    raw=read(c);execs=csv_rows(output(c)/'execution.csv')
    chk=csv_rows(dst/'windows.csv');dec=csv_rows(dst/'decisions.csv')
    assert len(chk)==len(raw)==len(arr)==400 and len(dec)==395
    same=0
    def eq(k,v,y):
        nonlocal same
        assert str(v)==str(y),(c.name,k,v,y)
        same+=1
    for k in 'case slots grants gate_windows pulses gate_idle low_slices low_core_slices isp_loss display_loss isp_due display_due npu0_tiles npu1_tiles highs'.split():eq(k,q[k],r[k])
    eq('mask',q['low_mask'],low['low_mask'])
    for i in range(2):eq('gap',q[f'npu{i}_max_gap_ps'],load(output(c)/'audit.json')[f'npu{i}_max_gap_ps'])
    if c.role!='U':
        for k in 'pass40 pass20 pass80 pass_unlimited'.split():eq(k,q[k],r[k])
    for j,(prev,x,y,e) in enumerate(zip(raw,arr,chk,execs),1):
        for k in 'slice slots grants period isp_loss display_loss'.split():eq(k,x[k],y[k])
        eq('mask',int(x['mask'],16),int(y['low_mask'],16))
        eq('g',x['gate'],y['gate_on'])
        eq('idle',x['blocked'],y['gate_idle'])
        for k,v in prev.items():
            if k.startswith('cpu'):eq(k,v,y[k])
        for i,dev in enumerate(['npu0','npu1','isp','display']):
            for a,b in zip(['new','accept','response','rejected','retry','inflight_delta','retained_delta'],['new','accepted','returned','rejected','retried','inflight_delta','pending_delta']):
                eq(a,prev[f'device{i}_'+a],y[f'{dev}_'+b])
        for i in range(2):eq('tiles',x[f'npu{i}'],y[f'npu{i}_tiles'])
        if j>5:
            for k in 'P S gate period decision_tick high pulse p_valid s_valid'.split():eq(k,e[k],dec[j-6][k])
    return dict(case=c.name,attempt=official(c).name,windows=len(chk),decisions=len(dec),checks=same,errors=0)
def write_summary(g,pre=False):
    dest=BATCH/'stages'/g;dest.mkdir(exist_ok=True,parents=True)
    cases=[c for c in mains() if c.group==g]+(refs() if g=='B' else [])
    if pre:cases=cases[:12]
    cache={};summary=[];masks=[];events=[];regions=[];actions=[];starts=[];checks=[];reg=[]
    with gzip.open(dest/'timeline.csv.gz','wt',compresslevel=5,newline='') as fp:
        for c in cases:
            r,l,arr,ch,tx,rg,ini=transform(c,cache)
            if not summary:
                w=csv.DictWriter(fp,fieldnames=arr[0],lineterminator='\n');w.writeheader()
            w.writerows(arr)
            if c.group!='R':
                checks.append(cross(c,r,l,arr))
                if c.group=='A' and c.reference:
                    ref=load(output(c)/'regression.json')
                    row=next(y for y in csv_rows((OLD if c.version==1 else PREV)/'summary.csv') if y['case']==c.reference.parent.name)
                    for k in 'cpu0_inst cpu1_inst cpu2_inst cpu3_inst npu0_tiles npu1_tiles low_slices slots grants isp_loss display_loss'.split():
                        assert int(row[k])==r[k],(c.name,k,r[k],row[k])
                    reg.append(dict(case=c.name,old_case=row['case'],points=ref['snapshots'],windows=ref['native_segments'],fields=ref['native_fields'],low=r['low_slices'],old_low=row['low_slices'],tiles=r['tiles'],errors=0))
            summary.append(r);masks.append(l);events+=tx;regions+=rg;actions+=ch;starts.append(ini)
            print(c.name,r['low_slices'],r['tiles'],r['pass40'],flush=True)
    for name,v in [('summary',[r for r in summary if r['source']=='new']),('low_masks',masks),('changes',actions),('transitions',events),('regions',regions),('startup',starts),('crosscheck',checks),('regression',reg)]:
        if v:table(dest/(name+'.csv'),v)
    if g=='B':
        rows=[r for r in summary if r['role']!='U']
        for t in rows:
            ref=next(rr for rr in rows if rr['role']=='P40' and rr['input']==t['input'])
            assert ref['mask_us']==t['mask_us']
            t['npu_grants']=t['npu0_requests']+t['npu1_requests']
            base=ref['npu0_requests']+ref['npu1_requests']
            t.update(flux_pct=(t['npu_grants']/base-1)*100,flux_confounded=int(abs(t['npu_grants']-base)*100>base),
                     d_hot_low=t['hot_low']-ref['hot_low'],d_low=t['low_slices']-ref['low_slices'],d_tiles=t['tiles']-ref['tiles'],
                     rel_pct=(t['tiles']/ref['tiles']-1)*100 if t['pass40'] and ref['pass40'] else '')
        table(dest/'b_compare.csv',rows)
    if g=='A':
        head=[]
        for c in cases:
            rr=read(c)
            for t in (100,300):
                m=next((e['t0_us'] for e in events if e['case']==c.name and e['event']==(1 if t==100 else 2)),None)
                n=int(float(m)//100) if m else t
                x=csv_rows(output(c)/'paired_100us.csv')
                head.append(dict(case=c.name,target=t*100,actual=m,pre10=sum(int(o['low']) for o in x[n-10:n]),post10=sum(int(o['low']) for o in x[n:n+10]),pre_inst=sum(z['cpu0_inst'] for z in rr[n-10:n]),post_inst=sum(z['cpu0_inst'] for z in rr[n:n+10])))
        table(dest/'boundary.csv',head)
    return summary
def compare(g,rows):
    dest=BATCH/'stages'/g
    roles=sorted({x['role'] for x in rows if x['role']!='U'})
    sums=[];pairs=[];agg=[]
    inputs=list(dict.fromkeys(x['input'] for x in rows))
    for role in roles:
        pts=[x for x in rows if x['role']==role];assert len(pts)==len(inputs)
        sums.append(dict(stage=g,role=role,n=len(pts),**{f:sum(x[f] for x in pts) for f in ['pass20','pass40','pass80','pass_unlimited','low_slices']},
          worst_low=max(x['low_slices'] for x in pts),min_ratio=min(x['min_ipc'] for x in pts),longest=max(x['longest_low_slices'] for x in pts),
          raw_tiles=sum(x['tiles'] for x in pts),raw_n0=sum(x['npu0_tiles'] for x in pts),raw_n1=sum(x['npu1_tiles'] for x in pts),max_gap=max(max(x['max_gap0_us'],x['max_gap1_us']) for x in pts),media_fail=sum(not x['media_pass'] for x in pts),cpu_fail=sum(not x['cpu_pass'] for x in pts)))
    for l,r in [('P40','F40'),('P40','F42'),('P40','RR40'),('P40','Once40'),('PS40','P40'),('PS40','F40'),('PS40','F42'),('F40','F42'),('P40','shift100'),('P40','shift198')]:
        if l not in roles or r not in roles:continue
        both=[];win=[];lose=[]
        for inp in inputs:
            a,b=[next(x for x in rows if x['input']==inp and x['role']==u) for u in [l,r]]
            if a['pass40'] and b['pass40']:both.append((a,b))
            elif a['pass40']:win.append(inp)
            elif b['pass40']:lose.append(inp)
            pairs.append(dict(group=g,input=inp,left=l,right=r,pass_l=a['pass40'],pass_r=b['pass40'],low_l=a['low_slices'],low_r=b['low_slices'],tiles_l=a['tiles'],tiles_r=b['tiles'],gain_pct=(a['tiles']/b['tiles']-1)*100 if a['pass40'] and b['pass40'] else ''))
        nl=sum(a['tiles'] for a,b in both);nr=sum(b['tiles'] for a,b in both)
        agg.append(dict(group=g,left=l,right=r,n=len(inputs),common=len(both),new_pass=len(win),new_fail=len(lose),left_common=nl,right_common=nr,gain_pct=round((nl/nr-1)*100,8) if nr else 'NA',added='|'.join(win),lost='|'.join(lose)))
    table(dest/'coverage.csv',sums);table(dest/'pairs.csv',pairs);table(dest/'common.csv',agg)
if __name__=='__main__':
    for g in sys.argv[1]:
        s=write_summary(g,len(sys.argv)>2)
        compare(g,s)
