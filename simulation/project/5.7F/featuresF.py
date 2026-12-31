"""Compact per-role branch and realized traffic checks from integer window evidence."""
from offlineF import *
from compareF import write
import statistics
def summarize(p):
    rows=[];states=[];br=[];counts=[];diffs=[];banks=[];indexed={}
    plans=keyed('cases.csv')
    s=keyed(p/'summary.csv')
    for name,g in groupby(read(p/'windows.csv.gz'),lambda x:x['case']):
        z=list(g);case=s[name];pol=case['role'];w=[int(r['width']) for r in z]
        cnt=Counter(w);assert len(z)==400 and sum(cnt.values())==400
        active=[j for j in range(5,400) if w[j]]
        changes=[j for j in range(5,400) if w[j]!=w[j-1]]
        st=Counter()
        u=case['input']
        if pol=='Multi12':
            for j in range(5,400):
                a=z[j-1];b=z[j];live=quiet=busy=matched=0
                for i in range(4):
                    if a[f'R{i}0']=='NA' or max(Q(a[f'R{i}{l}']) for l in [0,1])*20<=17:continue
                    matched|=1<<i
                    n=int(a[f'cpu{i}_inst']);r=int(a[f'reads{i}']);h=int(a[f'targets{i}'])
                    if not n:continue
                    if r==h==0:quiet|=1<<i
                    elif r>=1024 or (r>=256 and h>=1536):busy|=1<<i
                    else:live|=1<<i
                assert all(int(b[k])==v for k,v in [('matched',matched),('quiet',quiet),('dense',busy)])
                rule,width=('missing',w[j-1]) if a['P']=='NA' else ('no_match',0) if not matched else ('dense',20) if busy else ('zero',0) if quiet==matched else ('multi',12) if live.bit_count()>=2 else ('ordinary',4)
                assert width==w[j]
                st[rule]+=1
                st['two_match']+=int(matched.bit_count()>=2)
                st['two_live']+=int(live.bit_count()>=2)
                st['both02']+=int(matched&5==5)
                st['high02']+=int(busy and matched&5==5)
                st['both20']+=int(busy&5==5)
                st['low12']+=int(w[j]==12 and int(b['mask'],16)!=0)
                st['low4']+=int(w[j]==4 and int(b['mask'],16)!=0)
                st['low20']+=int(w[j]==20 and int(b['mask'],16)!=0)
                br.append(dict(case=name,j=j+1,signal_slice=j,role=pol,rule=rule,width=w[j],P=a['P'],
                   matched=matched,active=live,quiet=quiet,dense=busy,
                   service='|'.join(a[f'reads{i}'] for i in range(4)),targets='|'.join(a[f'targets{i}'] for i in range(4)),
                   cpu2_at_signal=a['cpu2_state'],cpu2_at_action=b['cpu2_state'],low_mask=b['mask'],blocked=b['blocked'],
                   **{f'R{i}{l}':a[f'R{i}{l}'] for i in (0,2) for l in (0,1)}))
            assert sum(st[k] for k in ['missing','no_match','dense','zero','multi','ordinary'])==395
            counts.append(dict(case=name,**{k:st[k] for k in ('missing','no_match','dense','zero','multi','ordinary','two_match','two_live','both02','high02','both20','low12','low4','low20')}))
        if case['group']=='dynamic':
            for phase in ('compute','chase','mixed'):
                sl=[r for r in z if r['cpu2_state']==phase]
                m=sum(int(q['mask'],16)!=0 for q in sl)
                states.append(dict(case=name,input=u,role=pol,state=phase,n=len(sl),low=m,low0=sum(bool(int(q['mask'],16)&1) for q in sl),
                     low2=sum(bool(int(q['mask'],16)&4) for q in sl),**{'w'+str(x):sum(int(q['width'])==x for q in sl) for x in (0,4,12,20)},
                     **{k:sumint(sl,k) for k in ['reads2','targets2','work_cpu2_loads','work_cpu2_IntMult','blocked','npu0','npu1','tiles0','tiles1']}))
        wrow=dict(case=name,width0=cnt[0],width4=cnt[4],width12=cnt[12],width20=cnt[20],changes=len(changes),
           instant_back=sum(w[j-2]==w[j]!=w[j-1] for j in range(6,400)),mask0_us=case['mask0_us'],mask1_us=case['mask1_us'],
           blocked0=case['blocked0'],blocked1=case['blocked1'],idle=case['natural_idle'],slots=case['slots'],grants=case['grants'])
        rows.append(wrow)
        sources=[]
        for k in range(6):
            values=[list(map(int,r['bank'+str(k)].split('|'))) for r in z]
            total=list(map(sum,zip(*values)))
            b=None
            if k>=4:b=k-4
            if k in (0,2):
                bk=case['bank' if not k else 'cpu2_bank']
                if bk.startswith('H'):b=int(bk[1:])
            inside=total[b] if b!=None else None
            if b!=None and sum(total):assert inside*100>=99*sum(total)
            sources.append(total)
            banks.append(dict(case=name,src=f'c{k}' if k<4 else f'n{k-4}',scheduled=sum(total),counts='|'.join(map(str,total)),expected=b if b!=None else '',outside=sum(total)-inside if inside!=None else '',valid100=sum(sum(v)>=32 for v in values)))
        indexed.setdefault(u,{})[pol]=z
        if pol=='Multi12':
            def state(r):return tuple(r[k] for k in ('begin_tick','end_tick','npu0','npu1','tiles0','tiles1','isp','display','slots','grants','blocked','mask')+tuple('bank'+str(i) for i in range(6))+tuple(f'cpu{i}_{e}' for i in range(4) for e in ['inst','cycles','targets','target_ticks','cross_targets','cross_ticks']))
            for role in ('P12','Zero20','P40','F40'):
                a=indexed[u][role]
                fd=next((j for j in range(400) if a[j]['width']!=z[j]['width']),400)
                assert fd>=5 and all(state(i)==state(k) for i,k in zip(a[:fd],z[:fd]))
                ng=lambda x:int(x['npu0'])+int(x['npu1'])
                diffs.append(dict(input=u,ref=role,identical_prefix=fd,
                   different_width=sum(x['width']!=y['width'] for x,y in zip(a,z)),different_grants=sum(ng(x)!=ng(y) for x,y in zip(a,z)),
                   grant_delta=sum(map(ng,z))-sum(map(ng,a)),diff_low=sum(x['mask']!=y['mask'] for x,y in zip(a,z))))
            del indexed[u]
    assert not indexed
    for key,data in [('widths',rows),('branches',counts),('decision_detail',br),('window_phase',states),('prefix',diffs),('services',banks)]:
        if data:write(p/(key+'.csv'),data)
        print(key,len(data))
if __name__=='__main__':summarize(Path(sys.argv[1]) if len(sys.argv)>1 else Path('tables'))
