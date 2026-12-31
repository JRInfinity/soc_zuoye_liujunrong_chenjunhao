"""Reconstruct C4 timing, eligibility, cost and counterfactual comparisons from serialised actions."""
from checks import *
from dataclasses import dataclass,asdict
from fractions import Fraction
from dynamics import check_run, replay
from phase41 import get_masks
from permutation import verify_probes, generate as permutations

FIXED=('fixed24','fixed28','fixed32','fixed36','fixed40')
ADAPT=('c2','c3p8')
PERIODIC=tuple(tag+str(p) for tag,p in it.product('pq',(500,1000,2000)))
ALERT=('demand','hybrid','alert')
REPLAY={'rd':'demand','rh':'hybrid'}
C4=PERIODIC+ALERT+tuple(REPLAY)
ALL=('cpu-only',)+FIXED+ADAPT+C4
DEV=('D5','D1')
HELD=tuple(''.join(z) for z in it.product('cd','SA',('75','90')))
END=40000

@dataclass(frozen=True)
class Event:
    t:int
    w:int
    p:int
    valid:int
    high:int
    residual:int
    @property
    def masking(self):return self.w>0

def parse(schedule):
    if not schedule:return []
    return [Event(*(int(f) for f in part.split(':'))) for part in schedule.split('|')]

def trigger(mode,g,w,signals=''):
    require(mode in C4 and g>=2 and w in (20,50,100))
    if mode in PERIODIC:
        require(signals=='' and g+w<int(mode[1:]))
        return list(range(100,END-g-w+1,int(mode[1:])))
    require(mode in ALERT and len(signals)==END//100 and set(signals)<=set('10'))
    need={'alert':1,'demand':g+w,'hybrid':g+100}[mode]
    ans=[]
    for k,y in enumerate(signals,1):
        t=k*100
        if y!='1' or (ans and t-ans[-1]<1000) or t+need>END:continue
        ans.append(t)
    return ans

def estimate(pre,post,npre,npost):
    require(min(pre,post,npre,npost)>=0)
    if npre<32 or npost<32 or pre==0 or post==0:return None
    return 1-Fraction(pre,post)

def masks(obs):
    m,h=0,0
    require(set(indexed(obs,'cpu'))==set('0123'))
    scores=[]
    for r in obs:
        v=estimate(*(int(r[k]) for k in ('pre_i','post_i','pre_n','post_n')))
        if v is None:continue
        i=int(r['cpu'])
        m|=1<<i
        if 20*v>=1:h|=1<<i
        scores.append((v,-i))
    if scores:
        e,k=max(scores)
        return m,h,-k,float(e)
    return m,h,'',''

def hybrid_stop(z,limit=320):
    require(limit>0)
    c=int(z['cpu'])
    require(c in (-1,0,1,2,3),z)
    v=0
    if c==-1:
        require(all(z['count'+str(k)] in ('','0','-1') for k in (20,50,100)))
        return 100
    for w in (20,50,100):
        q=int(z['count'+str(w)])
        require(q>=v,z)
        v=q
        if q>=limit:return w
    return 100

def slots_between(intervals,warm_ns=50000,initial=24):
    # A period change leaves the already scheduled next grant slot in place.
    # Count every opportunity with its old/new period, including masked natural empties.
    nxt=initial-warm_ns%initial
    total=0
    blocked_max=0
    end=0
    for u,p,gate in intervals:
        require(u>=end and p in (24,32) and nxt>end*1000)
        count=max(0,(1000*u-nxt)//p+1)
        nxt+=count*p
        total+=count
        if gate:blocked_max+=count
        end=u
    require(end==END and nxt>end*1000)
    return total,blocked_max

def recover(row,peer=None):
    name=row['case']
    x=row['mode']
    g,w=int(row['g']),int(row['w'])
    events=parse(row['schedule'])
    if x in REPLAY:
        require(peer and peer['mode']==REPLAY[x] and peer['input']==row['input'])
        expected=[(e.t,e.w) for e in parse(peer['schedule'])]
        require([(e.t,e.w) for e in events]==expected,name,'replay mismatch')
    else:
        expect=trigger(x,g,w,row['highs'])
        require([e.t for e in events]==expect,name,'incorrect trigger or cooldown')
    require(len(events)==int(row['starts']))
    cooldown=int(x[1:]) if x in PERIODIC else 1000
    spans=[]
    cursor=0
    masked=slow=on32=0
    last=24
    table=[]
    for j,e in enumerate(events):
        t=e.t
        require(e.p in (24,32) and 0<=e.high<=15 and 0<=e.valid<=15 and
                (e.high&e.valid)==e.high and e.residual in (0,1),name,e)
        expected_period=32 if (x=='alert' or (x in ('demand','hybrid')+PERIODIC[:3] and e.high)) else 24
        require(e.p==expected_period,name,'action',e)
        if x=='alert':require(e.w==e.high==e.valid==e.residual==0)
        elif x in ('hybrid','rh'):require(e.w in (20,50,100))
        else:require(e.w==w)
        endmask=t+(g+e.w if e.masking else 0)
        end=min(t+cooldown,END)
        require(cursor<=t<end and endmask<=end,name,'invalid sequence',e)
        if t>cursor:spans.append((t,24,False))
        if e.masking:spans.append((endmask,24,True))
        if end>endmask:spans.append((end,e.p,False))
        # Before an immediately consecutive action this is the previous period, not the reset value.
        prev=last if cursor==t else 24
        last=e.p
        cursor=end
        cost=endmask-t
        dwell=(end-endmask) if e.p==32 else 0
        masked+=cost
        slow+=dwell
        on32+=int(dwell>0)
        table.append(dict(case=name,input=row['input'],mode=x,idx=j+1,**asdict(e),
                          pre_p=prev,masked_us=cost,slow_us=dwell,actuated=int(dwell>0),end=end))
    spans.append((END,24,False))
    opportunities,masked_slots=slots_between(spans)
    for key,val in [('on32',on32),('masked_us',masked),('slow_us',slow),
                    ('residual',sum(e.residual for e in events))]:
        require(val==int(row[key]),name,key,row[key],val)
    if x not in REPLAY and x!='alert':
        require(sum(not e.valid for e in events)==int(row['invalid']),name,'validity')
    require(0<=int(row['blocked'])<=masked_slots,name,'masked count')
    profile=dict(case=name,input=row['input'],mode=x,starts=len(events),on32=on32,
            masked_us=masked,slow_us=slow,normal_us=END-slow-masked,
            starts_after_32=sum(z['pre_p']==32 for z in table),slots=opportunities,
            mask_slots=masked_slots,blocked=int(row['blocked']),residual=int(row['residual']),
            masked_pct=100*masked/END,slow_pct=100*slow/END,
            n0=int(row['n0']),n1=int(row['n1']),
            **{'w'+str(k):sum(e.w==k for e in events) for k in (20,50,100)})
    return table,profile

def verify_examples(events,stage='43C',included=('p1000','demand','hybrid')):
    obs=load(stage+'/probe_examples.csv')
    events_by={ (r['case'],r['t']):r for r in events if r['idx']<=5 and r['mode'] in included }
    seen=set()
    report=[]
    for (k,t),s in group(obs,'case','t').items():
        event=events_by[k,int(t)]
        valid,hi,cpu,emax=masks(s)
        require((valid,hi)==(event['valid'],event['high']) and all(int(r['w'])==event['w'] for r in s),k,t)
        report.append(dict(case=k,t=t,active=valid,high=hi,cpu=cpu,E=emax,p=event['p']))
        seen.add((k,int(t)))
    require(seen==set(events_by),'example coverage')
    emit(stage+'/探测信号抽核.csv',report)
    return len(report)

def verify_hybrid(events):
    expected={(r['case'],r['t']):r for r in events if r['mode']=='hybrid'}
    if not expected:return 0
    stops=load('43C/hybrid_stops.csv')
    require(len(stops)==len(expected))
    for z in stops:
        r=expected.pop((z['case'],int(z['t'])))
        require(hybrid_stop(z)==int(z['w'])==r['w'],z)
    require(not expected)
    return len(stops)

def evaluate(g,w,threshold):
    from compare import compare,delta
    verify_probes(permutations(),'43C/seed_fingerprints.csv','cd')
    src=indexed(load('43C/summary.csv'),'case')
    ids=indexed(src.values(),'input','mode')
    require(set(ids)==set(it.product(DEV+HELD,ALL)),'C4 matrix incomplete')
    ctrl=indexed(load('43C/control.csv'),'input','mode')
    require(set(ctrl)==set(it.product(DEV+HELD,C4)),'action coverage')
    low=get_masks(load('43C/low_masks.csv'))
    tracks=indexed(load('43C/feedback_tracks.csv'),'case')
    require(set(tracks)=={k for k,v in src.items() if v['mode'] in ADAPT})
    runs=[];actions=[];cost=[];segments=[];deltas=[]
    for k,z in src.items():
        inp=z['input'];x=z['mode'];hz=int(z['hz'])
        if inp in DEV:
            require(hz==75 and int(z['phase_us'])==(5000 if inp=='D5' else 100))
        else:
            require(z['seed']+z['layout']+str(hz)==inp and int(z['phase_us'])==500)
        base=ids[inp,'cpu-only']
        mask=low.get(k)
        stat=check_run(z,base,mask,hz)
        if not stat:continue
        runs.append(dict(condition=inp,**stat))
        if x not in C4:
            p,info,trace=replay(z,tracks.get(k),mask,threshold,hz)
            segments.extend(trace)
            continue
        obj=ctrl[inp,x]
        require(k==obj['case'] and (int(obj['g']),int(obj['w']))==(g,w),k,'unregistered setting')
        seq,profile=recover(obj,ctrl.get((inp,REPLAY.get(x))))
        require(profile['slots']==stat['slots'],k,'slots',profile['slots'],stat['slots'])
        require(0<=profile['blocked']<=stat['idle'] and 0<=profile['n0']+profile['n1']<=stat['grants'],k)
        actions.extend(seq)
        cost.append(profile)
    n=verify_examples(actions)
    nh=verify_hybrid(actions)
    for seed,kind in it.product('cd','SA'):
        bs=[ids[seed+kind+hz,'cpu-only'] for hz in ('75','90')]
        require(all(bs[0][f'cpu{c}_inst']==bs[1][f'cpu{c}_inst'] for c in range(4)),seed,kind)
    refs=indexed(runs,'condition','mode')
    for inp in DEV+HELD:
        ref=refs[inp,'fixed24']
        for x,re in [('p500','q500'),('p1000','q1000'),('p2000','q2000'),('demand','rd'),('hybrid','rh')]:
            a,b=refs[inp,x],refs[inp,re]
            net=delta(a,ref)
            added=delta(a,b)
            costonly=delta(b,ref)
            rec=dict(input=inp,mode=x,alone=re,primary0=ref['primary'],primary1=b['primary'],primary2=a['primary'],
                     target0=ref['target'],target1=b['target'],target2=a['target'])
            for f in ('tiles','tiles0','tiles1','gap_us','slowest_pp','low','longest','slots'):
                t='diff_'+f
                eq(net[t],added[t]+costonly[t])
                rec.update({f+'_probe':costonly[t],f+'_action':added[t],f+'_total':net[t]})
            deltas.append(rec)
    emit('43C/逐例指标.csv',runs)
    emit('43C/探测开销与占比.csv',cost)
    emit('43C/触发和决策时刻.csv',actions)
    emit('43C/对照组等待决策.csv',segments)
    emit('43C/探测与动作贡献拆分.csv',deltas)
    for label,ids in [('开发',DEV),('留出',HELD)]:
        compare('43C/'+label,[z for z in runs if z['condition'] in ids and z['mode'] not in REPLAY and not z['mode'].startswith('q')])
    print(len(runs),'C4 comparisons;',len(actions),'logged actions;',n,'examples checked;',nh,'adaptive widths checked')
    return runs,cost,actions

def test():
    require(len(ALL)==19 and len(HELD)==8)
    for p in (500,1000,2000):
        res=trigger('p'+str(p),2,100)
        require(len(res)==END//p and res[-1]==END-p+100)
    for g in (2,12,200):
        require(trigger('demand',g,100,'1'*400)==list(range(100,END,1000)))
    for m in ALERT:
        require(trigger(m,2,20,'0'*400)==[])
        require(trigger(m,2,20,'0'*399+'1')==[])
        require(trigger(m,2,20,'0'*398+'11')==([] if m=='hybrid' else [39900]))
    require(trigger('hybrid',100,50,'0'*397+'111')==[39800])
    require(estimate(95,100,32,32)==Fraction(1,20) and estimate(95,100,31,33) is None)
    require(estimate(102,100,32,32)<0 and estimate(0,100,48,99) is None)
    for a,b,c,w in ((320,'','',20),(319,320,'',50),(0,318,320,100),(12,31,42,100)):
        require(hybrid_stop(dict(cpu=3,count20=a,count50=b,count100=c))==w)
    demo=dict(case='test',input='D5',mode='demand',g=2,w=20,
              highs='1'+'0'*9+'1'+'0'*389,starts=2,on32=1,masked_us=44,
              slow_us=978,blocked=10,n0=31,n1=32,residual=1,invalid=1,
              schedule='100:20:32:5:4:0|1100:20:24:0:0:1')
    events,r=recover(demo)
    require(events[-1]['pre_p']==32 and r['starts_after_32']==1)
    replay={**demo,'mode':'rd','slow_us':0,'on32':0,'schedule':demo['schedule'].replace(':32:',':24:')}
    require(recover(replay,demo)[1]['slots']==sum(slots([24]*400)))
    for field,changed in (('slow_us',979),('on32',2),('highs','1'*400),('residual',0),
                          ('schedule',demo['schedule'].replace('32:5','32:1'))):
        try:recover({**demo,field:changed})
        except ValueError:continue
        raise AssertionError(field)
    print('C4 timing, equality, warm-up, replay, adaptive width and tamper tests passed.')
if __name__=='__main__':test()
