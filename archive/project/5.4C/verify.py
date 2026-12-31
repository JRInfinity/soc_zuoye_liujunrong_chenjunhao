"""Portable read-only integer audit of SOC54C (3.10+, Python standard library, no gem5 or old paths)."""
from pathlib import Path
import json,gzip,io,csv,hashlib,math
from fractions import Fraction as F
from collections import Counter
import sys
sys.dont_write_bytecode=True
from itertools import groupby
from collections import defaultdict
R=Path(__file__).resolve().parent
def sha(p,reader=open):
    h=hashlib.sha256();n=0
    with reader(p,'rb') as f:
        for buf in iter(lambda:f.read(1048576),b''):
            n+=len(buf);h.update(buf)
    return n,h.hexdigest()
def read(p,sep=','):
    with (R/p).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f,delimiter=sep))
def keys(p,k='case'):return {r[k]:r for r in read(p)}
def digest_csv(p):
    with p.open(encoding='utf-8-sig',newline='') as f:t=list(csv.reader(f))
    assert all(len(x)==len(t[0]) for x in t)
    b=io.StringIO(newline='')
    csv.writer(b,lineterminator='\n').writerows(t)
    return len(t)-1,len(t[0]),hashlib.sha256(b.getvalue().encode()).hexdigest()
def verify_files():
    mf=R/'catalog.csv'
    if mf.exists():
        catalog=read(mf)
        assert len(catalog)==len(set(r['path'] for r in catalog))
        for r in catalog:
            p=R/r['path']; assert p.resolve().is_relative_to(R)
            assert sha(p)==(int(r['bytes']),r['sha256']),p
        assert set(p.relative_to(R).as_posix() for p in R.rglob('*') if p.is_file() and p!=mf)=={r['path'] for r in catalog}
        print('File inventory PASS',len(catalog),sha(mf)[1])
    if (R/'transfer/fingerprints.csv').exists():
        for r in read('transfer/fingerprints.csv'):
            f=R/'transfer'/r['file']
            assert digest_csv(f)==(int(r['rows']),int(r['cols']),r['sha256'])
            parts=sorted(f.parent.glob(f.stem+'-part*.csv'))
            assert parts and sum((read(x) for x in parts),[])==read(f)
            assert max(x.stat().st_size for x in parts)<12000
    for spec in ['protocol.sha256','model/sha256.txt']:
        for s in (R/spec).read_text().splitlines():
            h,n=s.split('  ',1);assert sha(R/n)[1]==h,n
    for s in (R/'frozen_inputs.sha256').read_text().splitlines():
        h,n=s.split('  ',1)
        if not n.startswith('/'):assert sha(R/n)[1]==h,n
def raw():
    count=0
    for r in read('raw_files.csv'):
        p=R/r['path'];assert sha(p)==(int(r['bytes']),r['sha256']),p
        assert sha(p,gzip.open if r['codec']=='gzip' else open)==(int(r['raw_bytes']),r['raw_sha256']),p
        count+=1
    print('Raw file and plain stream digest PASS',count)
def eventlog(folder,stem):
    p=folder/(stem+'.jsonl')
    op=open
    if not p.exists():op=gzip.open;p=p.with_suffix('.jsonl.gz')
    with op(p,'rt',encoding='utf-8') as f:return [json.loads(x) for x in f]
def integers(c):
    out=R/'analysis'/c['case']/Path(c['run']).name
    return [{k:int(z) for k,z in r.items()} for r in read(out/'segments_100us.csv')]

def cal():
    raw=read('upstream/calibration_raw.csv');assert len(raw)==400
    ret=[]
    for i,c in enumerate(read('upstream/calibration.csv')):
        local=[a for a in raw if int(a['cpu'])==i]
        assert [int(a['slice']) for a in local]==list(range(1,101))
        for k in ['targets','target_ticks','native_misses','native_miss_ticks','cross_targets','cross_ticks']:
            f={'targets':'targets','target_ticks':'wait','native_misses':'miss','native_miss_ticks':'native_wait','cross_targets':'strict_cross','cross_ticks':'strict_cross_wait'}[k]
            assert sum(int(x[k]) for x in local)==int(c[f])
        assert all(a['target_ticks']==a['native_miss_ticks'] for a in local)
        ret.append(F(int(c['wait']),int(c['targets'])))
    assert len(ret)==4
    return ret
def pm(n):
    # Independent cost-to-go reconstruction of the constrained count-only design.
    import functools
    @functools.lru_cache(None)
    def opt(i,prev):
        if i==n:return 0,()
        a=6+i*395//n;b=6+(i+1)*395//n
        target=a+([1,5,2,4,3,0][i%6]*(b-a))//6
        best=(10**9,())
        for j in range(max(prev+5,6+10*((prev-6)//10+1),a),b):
            cost,s=opt(i+1,j);best=min(best,(cost+abs(j-target),(j,)+s))
        return best
    path=list(opt(0,0)[1]);assert len(path)==n
    return path
def numerical(q,s):assert abs(float(q)-float(s))<1e-13,(q,s)
def verify():
    from collections import deque
    s=keys('summary.csv');a=read('attempts.csv');m=keys('low_masks.csv');coef=cal()
    assert len(s)==60 and len(a)>=62 and len(m)==60
    assert len({(x['case'],x['attempt']) for x in a})==len(a)
    audit=keys('crosscheck.csv');assert set(audit)==set(s) and all(int(t['tests'])>30000 and int(t['differences'])==0 for t in audit.values())
    for r in a:
        dr=R/r['path']
        rec=json.loads((dr/'receipt.json').read_text())
        assert sha(dr/'command.txt')[1]==r['command_sha256'] and str(rec['exit'])==r['exit']
        assert rec['case']==r['case'] and rec['attempt']==r['attempt']
        assert r['selected']==str(int(rec['exit']==0))
        if rec['exit']==0:
            st=next(t for t in rec['raw'] if t['raw_file']=='stats.txt')
            assert (str(st['raw_bytes']),st['raw_sha256'])==(r['stats_bytes'],r['stats_sha256'])
            assert sha(dr/'config.ini')[1]==r['config_sha256']
    assert sum(int(x['selected']) for x in a)==62
    matrix=keys('manifest.csv')
    assert len(matrix)==62 and len(read('regression.csv'))==20
    assert all(x['differences']=='0' and x['snapshots']=='401' and x['native_segments']=='400' for x in read('regression.csv'))
    planned={int(z['n']):list(map(int,z['windows'].split('|'))) if z['windows'] else [] for z in read('pm_design.csv')}
    assert planned=={n:pm(n) for n in range(41)}
    ctrls=defaultdict(list);banks=defaultdict(list)
    for d in read('decisions.csv'):ctrls[d['case']].append(d)
    for d in read('bank_counts.csv'):banks[d['case']].append(d)
    assert set(ctrls)==set(s)==set(banks)
    timeline_count=0;edge_count=0;seen=Counter()
    totals={}
    for key,r in s.items():
        base=s[r['base_case']];assert base['mode']=='cpu-only' and base['addr']==r['addr']
        c=matrix[key];assert r['mode']==c['mode'] and r['initial_period']==c['base']
        mode=r['mode'];origin=int(c['base']);U=mode=='cpu-only'
        assert origin==(24 if U else int(mode[-2:]))
        q=mode[:-2];layout=r['addr'];seen[layout,mode]+=1
        assert sha(R/r['run']/'mapping.json')==sha(R/base['run']/'mapping.json')
        pairs=integers(r);refs=integers(base)
        gate=0;previous=0;used=set();pulses=[];low='';prev=origin
        vectors=deque(maxlen=5)
        config=R/r['run'];opens=dict(eventlog(config,'openings'));edges=eventlog(config,'edges')
        fst={x[0]:x[1:] for x in eventlog(config,'first_block')}
        fine=mode.startswith(('p','s'))
        assert len(edges)==(4001 if fine else 401) and len(opens)==400 and len(pairs)==400
        grants=[0]*4;blocked=0;nxt=0 if U else 25000000000+(origin-50000%origin)*1000
        pslist=[]
        if q=='pm':
            case2=key.replace('-pm','-ps')
            pslist=planned[int(s[case2]['pulses'])]
            file=R/'pm'/(key+'.json')
            assert json.loads(file.read_text())['windows']==pslist and sha(file)[1]==file.with_suffix('.sha256').read_text().split()[0]
        for j,(x,b,d,bank) in enumerate(zip(pairs,refs,ctrls[key],banks[key],strict=True),1):
            assert j==x['slice']==b['slice']==int(d['slice'])==int(bank['slice'])
            tick=25000000000+(j-1)*100000000
            assert x['begin_tick']==b['begin_tick']==tick==int(d['decision_tick']) and x['end_tick']==b['end_tick']==tick+100000000
            v=[[int(a) for a in bank[k].split('|')] for k in ('c0','c1','c2','c3','n0','n1')]
            assert all(len(row)==16 and min(row)>=0 for row in v)
            mask=sum(1<<i for i in range(4) if 10*x[f'cpu{i}_inst']*b[f'cpu{i}_cycles']<9*b[f'cpu{i}_inst']*x[f'cpu{i}_cycles'])
            low+=format(mask,'x')
            assert d['mask']==low[-1] and int(d['low'])==int(mask>0)
            pulse=0
            if j>5:
                z=[[sum(col) for col in zip(*m0)] for m0 in zip(*vectors)]
                counts=list(map(sum,z));sv={};pv={}
                for i in range(4):
                    n=pairs[j-2][f'cpu{i}_targets']
                    if n>=32:sv[i]=F(pairs[j-2][f'cpu{i}_target_ticks'],n)/coef[i]
                    if min(counts[i],counts[4],counts[5])>=32:
                        for l in (4,5):pv[i,l]=F(sum(ai*aj for ai,aj in zip(z[i],z[l])),counts[i]*counts[l])
                P=max(pv.values(),default=None);S=max(sv.values(),default=None)
                assert (str(P) if pv else '')==d['P'] and (str(S) if sv else '')==d['S']
                assert int(d['s_valid'])==sum(1<<h for h in sv) and int(d['p_valid'])==sum(1<<i for i,h in pv if h==4)
                assert int(d['leader'])==(max(sv,key=sv.get) if sv else -1)
                if q in ('p','ps','pm') and pv:gate=int(20*P>17)
                alarm=bool(sv) and S>F(28,25)
                assert int(d['high'])==alarm
                bucket=(j-6)//10
                if q in ('s','ps'):
                    why='missing' if not sv else 'normal' if not alarm else 'block' if bucket in used else 'spacing' if j-previous<5 else 'cap' if len(pulses)>=40 else 'pulse'
                    pulse=int(why=='pulse')
                elif q=='pm':pulse=int(j in pslist);why='scheduled' if pulse else 'other'
                else:why='disabled'
                assert d['reason']==why
                if pulse:
                    assert j-previous>=5 and bucket not in used
                    previous=j;used.add(bucket);pulses.append(j)
            vectors.append(v)
            period=origin+pulse
            assert [int(d[h]) for h in ('gate','pulse','period','prev_period')]==[gate,pulse,period,prev]
            assert int(d['kept_slot'])==nxt
            for pos,h in enumerate(opens[j]):
                assert h[0]==nxt+period*1000*pos and h[4]==h[0]+period*1000 and h[5]==period
            assert len(opens[j])==(0 if U else 4)
            if not U:assert int(d['second_slot'])==nxt+period*1000
            width=10 if fine else 1
            a0=(j-1)*width;end=edges[a0+width][1]
            for h in range(width):
                t,g,mk,_,_,p=edges[a0+h];e=edges[a0+h+1][1]
                idx=(j-1)*5+h//2
                assert g[0]==tick+(h//2*20+(4 if h%2 else 0))*1000000 and g[4]==nxt and not g[2]
                assert mk==(1<<(idx%2) if gate and h%2==0 else 0) and e[1]==mk and e[5]==p==period
                count=1+(e[0]-nxt)//(1000*p) if nxt else 0
                nxt+=count*p*1000
                dx=[b1-a1 for a1,b1 in zip(g,e)]
                assert nxt==e[4] and count==dx[6]==dx[7]+dx[8]+dx[9] and dx[7]==sum(dx[18:22])
                assert dx[9]==dx[14]+dx[15] and not any(dx[16:18]) and dx[12:14]==dx[20:22]
                for i in range(2):assert dx[10+i]==dx[14+i]+dx[18+i] and dx[(18 if mk==1<<i else 14)+i]==0
                edge_count+=1
            step=[b1-a1 for a1,b1 in zip(edges[a0][1],end)]
            assert step[6:10]==[x['dma_budget.slots'],x['dma_budget.grants'],x['natural_idle'],x['gate_idle']]
            assert int(d['slots'])==step[6] and int(d['grants'])==step[7] and int(d['blocked'])==step[9]
            blocked+=step[9]
            if step[9]:
                z0,z1=fst[(j-1)*100]
                assert z0[4]==z1[0]==int(d['first_block_tick']) and z0[9]+1==z1[9]==edges[a0][1][9]+1
            for i in range(4):
                pref='device%d_'%i
                n=x[pref+'new'];grants[i]+=n
                assert n==step[18+i]==int(d[('npu0','npu1','isp','display')[i]])
                assert n-x[pref+'accept']==x[pref+'retained_delta']==x[pref+'rejected']-x[pref+'retry']
                assert x[pref+'accept']-x[pref+'response']==x[pref+'inflight_delta']
            prev=period;timeline_count+=1
        assert len(pulses)==int(r['pulses'])<=40 and blocked==int(r['gate_idle']) and m[key]['low_mask']==low
        assert int(r['low_slices'])==400-low.count('0')
        assert sum(grants)==int(r['grants'])
        for i in range(2):
            assert grants[i]==int(r[f'npu{i}_requests'])==int(r[f'npu{i}_tiles'])*20+int(r[f'npu{i}_unfinished_delta'])
            assert sum(x[f'npu{i}.completedTiles'] for x in pairs)==int(r[f'npu{i}_tiles'])
        assert int(r['isp_loss'])==sum(x['stream0.overflowLines'] for x in pairs)
        assert int(r['display_loss'])==sum(x['stream1.underflowLines'] for x in pairs)
        ipc=[]
        for i in range(4):
            a,b='cpu%d_inst'%i,'cpu%d_cycles'%i
            for h in (a,b):
                assert sum(x[h] for x in pairs)==int(r[h]) and base[h]==r['base_'+h]
            ipc.append(F(int(r[a])*int(base[b]),int(r[b])*int(base[a])))
            numerical(ipc[-1],r[f'cpu{i}_ratio'])
        if not U:
            ok=min(ipc)>=F(9,10) and int(r['isp_loss'])+int(r['display_loss'])==0
            for bound in (20,40,80):assert int(r['pass'+str(bound)])==int(ok and low.count('0')>=400-bound)
            assert int(r['pass_unlimited'])==int(ok)
        totals[key]=set(pulses)
    assert len(seen)==60 and all(v==1 for v in seen.values())
    for a in read('pm_match.csv'):
        x,y=totals[a['ps']],totals[a['pm']]
        assert len(x)==len(y)==int(a['n']) and len(x&y)==int(a['overlap'])
    for a in read('coverage.csv'):
        cases=[r for r in s.values() if r['mode']==a['mode']]
        assert len(cases)==5
        for f in ('pass20','pass40','pass80','pass_unlimited','tiles','gate_windows','pulses'):assert int(a[f])==sum(int(r[f]) for r in cases)
    for a in read('common.csv'):
        common=[(r,s[r['input']+'-'+a['rhs']]) for r in s.values() if r['mode']==a['lhs'] and r['pass40']=='1' and s[r['input']+'-'+a['rhs']]['pass40']=='1']
        assert len(common)==int(a['common'])
        if common:
            l=sum(int(x['tiles']) for x,y in common);r=sum(int(y['tiles']) for x,y in common)
            assert int(a['tiles_l'])==l and int(a['tiles_r'])==r
            numerical(l/r-1,a['rel_tiles'])
    print('PASS 41 PM plans, 60 roles incl. 10 PM, 20 historical regressions,',timeline_count,'windows,',edge_count,'scheduling intervals, all matched comparisons')
if __name__=='__main__':
    if not __debug__:raise RuntimeError('Do not disable assertions')
    verify_files();verify()
    if '--raw' in sys.argv:raw()
