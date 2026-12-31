"""All comparisons are on common U, no comparisons of successful subsets with different inputs."""
from pathlib import Path
from itertools import groupby
import csv,gzip,sys,os,json,hashlib
from collections import defaultdict,Counter
from statistics import median
from fractions import Fraction
T=Path('tables')
NA='NA'
def rows(p):
    p=Path(p)
    with (gzip.open if p.suffix=='.gz' else open)(p,'rt',encoding='utf-8-sig',newline='') as f:yield from csv.DictReader(f)
def write(name,tab):
    with open(T/(name+'.csv'),'w',newline='',encoding='utf8') as f:
        w=csv.DictWriter(f,fieldnames=tab[0],lineterminator='\n');w.writeheader();w.writerows(tab)
def sumi(a,k):return sum(int(x[k]) for x in a)
def pc(x,y):return 100*(x-y)/y if y else NA
def ratio(x,y):return x/y if y else NA
def amount(a):return int(a['npu0_requests'])+int(a['npu1_requests'])
def timeline(m,w):
    name=m['case']
    d=Path(m['run']) if m['origin']=='D' else Path('baseline/proof')/name
    with open(d/'cpu0_phase.tsv') as f:marks=list(csv.DictReader(f,delimiter='\t'))
    assert len(marks)==int(m['cpu0_marks'])
    events={}
    if (d/'release_witness.jsonl').exists():
        events={q['decision_t']*1000000+30_000_000_000:q['slot'] for q in map(json.loads,(d/'release_witness.jsonl').read_text().splitlines())}
    for idx,b in enumerate(marks[1:],1):
        t=int(b['actual_tick'])
        e=int(marks[idx+1]['actual_tick']) if idx+1<len(marks) else 70_000_000_000
        state=b['state']
        level=(20 if m['role']=='Zero20' else 12) if state=='stream' else 0
        firstwin=next(z for z in w if int(z['begin_tick'])<t<=int(z['end_tick']))
        eligible=[z for z in w if t<=int(z['begin_tick'])<e]
        found=next((z for z in eligible if int(z['width'])==level),None)
        old=int(firstwin['width'])
        status='already' if old==level else 'entered' if found else 'absent'
        t1=t if status=='already' else int(found['begin_tick']) if found else None
        t2=None
        if status=='entered':
            t2=(int(found['first_block_tick']) if level and found['first_block_tick'] else events.get(t1) if not level else None)
            if t2 and not t1<t2<e:t2=None
        seq=[old]+[int(z['width']) for z in eligible]
        yield dict(case=name,role=m['role'],idx=idx,state=state,target_tick=b['target_tick'],actual_tick=t,end=e,start_width=old,goal=level,status=status,
            decision=t1 or NA,first_witness=t2 or NA,lat_us=(t1-t)/1e6 if t1 else NA,wit_us=(t2-t1)/1e6 if t2 else NA,
            flips=sum(x!=y for x,y in zip(seq,seq[1:])),depart=sum(x==level and y!=level for x,y in zip(seq,seq[1:])),widths='|'.join(map(str,seq)))
def get_inputs(S):
    return [r for r in S.values() if r['role']=='U']
def contrasts(S):
    methods=('F40','P40','P12','Boost','Joint','Zero12','Zero20')
    pairs=[('Joint','Zero12'),('Boost','Zero12'),('P40','Zero12'),('P12','Zero12'),('F40','Zero12'),('Zero12','Zero20'),('Boost','Zero20'),('Joint','Zero20'),('P12','Zero20'),('P40','Zero20'),('F40','Zero20')]
    cov=[];allpairs=[];ag=[];hard=[]
    names={r['input'] for r in S.values() if r['role']=='P20'}
    for g in ('chain','phase','stream','dual','all','hard','heavy'):
        U=[z for z in get_inputs(S) if (z['group']!='heavy' if g=='all' else z['input'] in names if g=='hard' else z['group']==g)]
        opts=methods[:-1] if g=='heavy' else (*methods,'P16','P20') if g=='hard' else methods
        for v in opts:
            a=[S[z['input']+'-'+v] for z in U]
            if not all(y['case'] in S for y in a):continue
            f=[z for z in a if not int(z['pass40'])]
            if g=='hard':hard+=a
            cov.append(dict(group=g,role=v,n=len(a),**{k:sumi(a,k) for k in ('cpu_pass','media_pass','pass20','pass40','pass80','pass_unlimited')},
                worst_low=max(int(x['low_slices']) for x in a),worst_core=min(float(x['min_ipc']) for x in a),longest_low=max(int(x['longest_low_slices']) for x in a),
                max_gap_us=max(float(x[k]) for k in ['max_gap0_us','max_gap1_us'] for x in a),failed='|'.join(x['input'] for x in f) or '-'))
        for r,v in pairs+([('P12','P16'),('P12','P20'),('P16','P20'),('P20','Zero20')] if g=='hard' else []):
            if r not in opts or v not in opts:continue
            batch=[];old=[];new=[]
            for u in U:
                a,b=(S[u['input']+'-'+m] for m in (r,v))
                assert a['base_case']==b['base_case']==u['case']
                status={('1','1'):'both',('1','0'):'lost',('0','1'):'rescued',('0','0'):'neither'}[a['pass40'],b['pass40']]
                ok=status=='both'
                if ok:old.append(a);new.append(b)
                batch.append(dict(group=g,input=u['input'],ref=r,candidate=v,status=status,
                    low_a=a['low_slices'],low_b=b['low_slices'],d_low=int(b['low_slices'])-int(a['low_slices']),
                    grant_a=amount(a),grant_b=amount(b),grant_pct=pc(amount(b),amount(a)),flow_gt_1pct=int(100*abs(amount(a)-amount(b))>amount(a)),
                    **{f'ipc{i}_pp':100*(int(b[f'cpu{i}_inst'])-int(a[f'cpu{i}_inst']))/int(u[f'cpu{i}_inst']) for i in range(4)},
                    **{f'low{i}_delta':int(b[f'low{i}'])-int(a[f'low{i}']) for i in range(4)},
                    common_dtiles=int(b['tiles'])-int(a['tiles']) if ok else NA,common_pct=pc(int(b['tiles']),int(a['tiles'])) if ok else NA,
                    **{f'delta_{k}':(float(b[k])-float(a[k]) if ok and NA not in [a[k],b[k]] else NA) for k in ['npu0_tiles','npu1_tiles','max_gap0_us','max_gap1_us','useful','useful2','work_IntMult']}))
            if g not in ('chain','phase','stream','dual'):allpairs+=batch
            cnt=Counter(x['status'] for x in batch)
            def which(s):return '|'.join(z['input'] for z in batch if z['status']==s) or '-'
            ag.append(dict(group=g,ref=r,candidate=v,n=len(U),passed_a=cnt['both']+cnt['lost'],passed_b=cnt['both']+cnt['rescued'],both=cnt['both'],
                 rescued=cnt['rescued'],lost=cnt['lost'],neither=cnt['neither'],
                 tiles_a=sumi(old,'tiles') if old else NA,tiles_b=sumi(new,'tiles') if old else NA,pct=pc(sumi(new,'tiles'),sumi(old,'tiles')),
                 **{k+'_'+s:sumi(tab,k) if tab and all(x[k]!=NA for x in tab) else NA for s,tab in [('a',old),('b',new)] for k in ('npu0_tiles','npu1_tiles','npu0_requests','npu1_requests','gate_idle')},
                 **{k+'_'+s:max(float(x[k]) for x in tab) if tab else NA for s,tab in [('a',old),('b',new)] for k in ('max_gap0_us','max_gap1_us')},
                 gains=which('rescued'),losses=which('lost'),common_fail=which('neither')))
    write('coverage',cov);write('paired',allpairs);write('aggregate',ag);write('hard',hard)

def groups():
    for path in [Path('baseline/C.csv.gz'),Path('baseline/B.csv.gz'),T/'windows.csv.gz']:
        for name,g in groupby(rows(path),lambda q:q['case']):
            w=list(g)
            assert len(w)==400,name
            yield name,w
def profile(S):
    DC=[];action=[];ph=[];dual=[];same=[];service=[];state=[];oldkeys={}; n=0
    for name,w in groups():
        n+=1
        m=S[name];role=m['role'];g=m['group']
        if role=='U':continue
        x=w[5:]
        widths=[int(z['width']) for z in w]
        flags=[int(z['matched']) for z in x]
        sig=''.join('04cagk'[[0,4,12,8,16,20].index(i)] for i in widths)
        assert len(sig)==400
        keys=['cpu%d_%s'%(i,k) for i in range(4) for k in ('inst','cycles','target_ticks','targets')]+['bank%d'%i for i in range(6)]+['slots','blocked','grants','tiles0','tiles1','mask','isp','display','npu0','npu1','work_loads','work_stores','work_IntMult']
        h=hashlib.sha256(('\n'.join(','.join(z[k] for k in keys) for z in w)+'\n').encode()).hexdigest()
        ident=(m['input'],sig)
        if ident in oldkeys:
            ref,old=oldkeys[ident]
            assert h==old,(ref,name)
            same.append(dict(input=m['input'],first=ref,other=name,equal_windows=400,fields=len(keys),digest=h))
        else:oldkeys[ident]=(name,h)
        changes=sum(a!=b for a,b in zip(widths,widths[1:]))
        assert changes==int(m['width_changes'])
        action.append(dict(case=name,role=role,valid=sum(t['P']!=NA for t in w[4:-1]),match=sum(bool(z) for z in flags),
            multi=sum(z.bit_count()>1 for z in flags),quiet_match=sum(z['matched']!='0' and z['matched']==z['quiet'] for z in x),
            any_dense=sum(z['dense']!='0' for z in x),changes=changes,instant_back=sum(a==c and a!=b for a,b,c in zip(widths,widths[1:],widths[2:])),
            **{k:m[k] for k in ('width0','width4','width12','width16','width20','gate_idle','mask0_us','mask1_us','blocked0','blocked1','same_tick')},sig=sig))
        if g=='dual':
            dual.append(dict(case=name,both=sum(i&5==5 for i in flags),both_quiet=sum(int(z['quiet'])&5==5 for z in x),
                quiet_dense=sum((int(z['quiet'])&1 and int(z['dense'])&4>0) or (int(z['quiet'])&4 and int(z['dense'])&1>0) for z in x),
                **{k+str(i):sum(bool(int(z[k])&(1<<i)) for z in x) for i in [0,2] for k in ['matched','dense','quiet']},
                **{k:m[k] for k in ('width0','width4','width12','width16','width20','low0','low2','low_slices','pass40')}))
        if g=='phase':
            if role in ('Joint','Boost','Zero12','Zero20'):
                DC.extend(timeline(m,w))
            for s in ['compute','stream','mixed']:
                sel=[z for z in w if z['cpu0_state']==s]
                ph.append(dict(case=name,input=m['input'],role=role,state=s,n=len(sel),low=sum(z['mask']!='0' for z in sel),
                  low0=sum(int(z['mask'],16)&1 for z in sel),
                  **{f'w{i}':sum(int(z['width'])==i for z in sel) for i in (0,4,12,16,20)},
                  **{k:sumi(sel,k) for k in ('blocked','npu0','npu1','tiles0','tiles1','work_stores','work_IntMult','reads0','targets0','cpu0_inst','base_cpu0_inst')}))
        sums=defaultdict(Counter)
        for z in rows(Path('pressureD')/(name+'.csv.gz')):
            k=z['src']+'_'+z['rw']
            for col in ('total','hit','closed','conflict','wait_select_ps','wait_command_ps','wait_end_ps','readq_sum','writeq_sum'):sums[k][col]+=int(z[col])
        for i in range(4):
            assert sums['cpu%d.data_R'%i]['total']==sumi(w,'reads%d'%i)
        for k,s in sorted(sums.items()):
            if s['total']:
                service.append(dict(case=name,source=k,**s,wait_select_ns=s['wait_select_ps']/s['total']/1000,
                    wait_command_ns=s['wait_command_ps']/s['total']/1000,conflict_per_k=1000*s['conflict']/s['total']))
    assert n==280
    for k,l in groupby(DC,lambda z:z['case']):
        ev=list(l)
        for s in ('compute','stream'):
            hits=[z for z in ev if z['state']==s]
            entered=[z['lat_us'] for z in hits if z['status']=='entered']
            witnessed=[z['wit_us'] for z in hits if z['wit_us']!=NA]
            state.append(dict(case=k,role=S[k]['role'],state=s,n=len(hits),entered=len(entered),
                already=sum(z['status']=='already' for z in hits),absent=sum(z['status']=='absent' for z in hits),
                median_us=median(entered) if entered else NA,min_us=min(entered,default=NA),max_us=max(entered,default=NA),
                witnesses=len(witnessed),median_witness_us=median(witnessed) if witnessed else NA,
                depart=sum(z['depart'] for z in hits)))
    for file,tab in [('transitions',DC),('activity',action),('lag',state),('phase',ph),('dual',dual),('identical',same),('service',service)]:write(file,tab)
def main():
    S={x['case']:x for x in rows(T/'summary.csv')}
    assert len(S)==280
    contrasts(S)
    profile(S)
if __name__=='__main__':main()
