"""Independent checks on time-matched 4-CPU outcomes and the live feedback paths."""
import statistics as st
from fractions import Fraction
from checks import *
from response import responses, direction_summary, condition_stats

FIXED=('fixed24','fixed28','fixed32','fixed36','fixed40')
ADAPT=('c1','c2','c3p4','c3p8')
HEAD=('cpu-only',)+FIXED
def cap(hz):
    return min(96,4*(10**9//(4*2*(1920*3//64)*1080*hz)))
def due(hz,video='isp',roi_us=40000):
    # event k at epoch + ceil(k/f_line). 50 us prefill applies only to display.
    require(video in ('isp','display'))
    first=50 if video=='isp' else 0
    count=lambda us:us*hz*1080//1_000_000
    return count(first+roi_us)-count(first)

def check_run(r,b,mask,hz=75):
    name=r['case']
    require(r['base_case']==b['case'] and b['mode']=='cpu-only' and
            r['phase_us']==b['phase_us'],name,'wrong baseline')
    require(int(r['segments'])==int(b['segments'])==400,name)
    for e in (r,b):
        require(int(e['roi_end_ps'])-int(e['roi_start_ps'])==40_000_000_000 and
                int(e['roi_start_ps'])==25_000_000_000,e['case'],'ROI time')
        require(0<=int(e['max_switch_error_ps'])<100_000_000,e['case'],'switch delayed by >= 1 segment')
    inst=[int(r[f'cpu{i}_inst']) for i in range(4)]
    base=[int(b[f'cpu{i}_inst']) for i in range(4)]
    ratios,bits=check_ipc(inst,base)
    for i in range(4):
        k=f'cpu{i}'
        require(int(r[f'base_{k}_inst'])==base[i],name,i)
        require(int(r[k+'_cycles'])==int(r['base_'+k+'_cycles'])==int(b[k+'_cycles'])==40_000_000,name,k)
        eq(r[k+'_ratio'],ratios[i])
    pure=r['mode']=='cpu-only'
    require(int(r['cpu_pass'])==int(not bits),name,'CPU criteria')
    losses=0
    for d in ('isp','display'):
        need=0 if pure else due(hz,d)
        require(int(r[d+'_due'])==need,name,d,'raster')
        lost=int(r[d+'_loss'])
        require(0<=lost<=need and int(r[d+'_delivered'])+lost==need,name,d,'delivered+lost')
        losses+=lost
    passed=not bits and not losses
    require(pure and r['quality_pass'] in ('','1') or not pure and int(r['quality_pass'])==passed,name)
    tiles=[int(r['npu%d_tiles'%i]) for i in range(2)]
    g=int(r['grants'])
    s=int(r['slots'])
    require(g<=s and min(tiles)>=0 and s>=0,name)
    if pure:
        require(s==g==sum(tiles)==0 and float(r['worst_short'])==1.0,name)
        require(not int(r['low_slices']) and not int(r['low_core_slices']),name)
        return
    require(min(tiles)>0 and g>0,name)
    gaps=[float(r[f'max_gap{i}_us']) for i in range(2)]
    require(all(40_000/(q+1)<=gap+1e-6<=40000.000001 for q,gap in zip(tiles,gaps)),name,'gap bound')
    low=mask_stats(mask)
    require(low['n']==400 and low['low']==int(r['low_slices']) and low['corelow']==int(r['low_core_slices']) and
            low['longest']==int(r['longest_low_slices']),name,'short slices')
    require((float(r['worst_short'])<.90)==bool(low['low']),name)
    return dict(case=name,mode=r['mode'],phase_us=int(r['phase_us']),hz=hz,
       **{f'r{i}':v for i,v in enumerate(ratios)},rmin=min(ratios),worst_core=ratios.index(min(ratios)),
       worst_short=float(r['worst_short']),**low,tiles0=tiles[0],tiles1=tiles[1],tiles=sum(tiles),
       share0=tiles[0]/sum(tiles),gap0=gaps[0],gap1=gaps[1],gap=max(gaps),
       isp_loss=int(r['isp_loss']),display_loss=int(r['display_loss']),slots=s,grants=g,idle=s-g,
       cpu_ok=int(not bits),primary=int(passed),target=int(passed and low['low']*10<=low['n']))

def track(t,sample_us=100):
    per=list(map(int,t['periods'].split('|')))
    w=[None if v=='' else float(v) for v in t['max_wait'].split('|')]
    core=t['cores']
    require(len(per)==len(w)==len(core)==40000//sample_us,t['case'])
    require(all((m=='-' and q is None) or (m in '0123' and q is not None) for m,q in zip(core,w)))
    if 'signals' in t and t['signals']:
        require(''.join('M' if v is None else 'U' if v>1.12 else 'D' if v<1.05 else 'H' for v in w)==t['signals'],t['case'])
    return per,w,core

def select_threshold(governors):
    c2=[r for r in governors if r['mode']=='c2']
    require(sorted([int(r['phase_us']) for r in c2])==[100,500,5000],'C2 development matrix')
    entries=[]
    for t in c2:
        _,w,c=track(t)
        for i,v in enumerate(w[:-1]):
            if v is not None and v>1.12:
                entries.append(dict(case=t['case'],phase_us=t['phase_us'],end_us=(i+1)*100,cpu=int(c[i]),ratio=v))
    require(entries,'No >1.12 observations')
    entries.sort(key=lambda x:(x['ratio'],x['case'],x['end_us']))
    rank=(9*len(entries)+9)//10
    threshold=entries[rank-1]['ratio']
    for i,k in enumerate(entries,1):
        k.update(rank=i,selected=int(i==rank),gt_T=int(k['ratio']>threshold),gt_130=int(k['ratio']>1.30))
    return threshold,rank,entries

def signal(x,T):
    if x is None:return 'M'
    if x<1.05:return 'D'
    if x<=1.12:return 'H'
    if T is not None and x>T:return 'S'
    return 'U'

def from_level(p,level,old,limit,need,step=0):
    require(level in 'MDHUS')
    streak=old+1 if level in 'US' else 0
    if level=='S' and step:return min(limit,p+step),streak,'fast'
    if streak>=need:return min(limit,p+4),streak,'up'
    if level=='D':return max(8,p-4),0,'down'
    return p,streak,('pending' if streak else 'none' if level=='M' else 'stay')

def replay(r,t,mask,threshold=None,hz=75,sample_us=100):
    mode=r['mode']
    live=mode not in FIXED
    step={'c3p4':4,'c3p8':8,'c3ref':8,'c3guard':8}.get(mode,0)
    T=1.30 if mode=='c3ref' else threshold if step else None
    require(not step or T and T>1.12,mode,T)
    require(sample_us in (50,100,200),r['case'],'sample period')
    nsteps=40000//sample_us
    if live:
        require(mode in ADAPT+('c3ref','c3guard') and t['case']==r['case'],r['case'])
        coded='period_code' in t
        if coded:
            require(mode in ADAPT+('c3ref',) and threshold is not None)
            periods=[8+4*int(x,16) for x in t['period_code']]
            core=t['cores']
            levels=t['levels']
            require(len(periods)==len(levels)==len(core)==nsteps and max(periods)<=cap(hz),r['case'])
            require(set(core)<=set('0123-') and all((c=='-')==(z=='M') for c,z in zip(core,levels)))
            wait=[None]*nsteps  # PC sent the exact threshold class, never substitute an invented numeric ratio
        else:
            periods,wait,core=track(t,sample_us)
            levels=''.join(signal(v,T if T is not None else threshold) for v in wait)
        if mode=='c3guard':
            require(len(t['qualified'])==nsteps and set(t['qualified'])<={'0','1'},'fast gate')
        require(periods[0]==24,r['case'],'initial')
    else:
        periods=[int(mode[5:])]*nsteps
    counts=flips(periods)
    for k,f in [('up','up'),('down','down'),('reverse','flips')]:
        require(int(r[f])==counts[k],r['case'],f,r[f],counts[k])
    scheduled=slots(periods,step_ns=sample_us*1000)
    require(sum(scheduled)==int(r['slots']),r['case'],'slot total',sum(scheduled),r['slots'])
    if not live:return periods,None,[]
    streak=0
    events=[]
    first_ns=periods[0]-50_000%periods[0]
    for i,(p,v,c) in enumerate(zip(periods,wait,core)):
        next_ns=first_ns+p*scheduled[i]-sample_us*1000
        require(0<next_ns<=p,r['case'],i,'pending opportunity',next_ns)
        first_ns=next_ns
        confirm=1 if mode=='c1' else 2
        ordinary=from_level(p,levels[i],streak,cap(hz),confirm)[0]
        eligible=mode!='c3guard' or t['qualified'][i]=='1'
        if mode=='c3guard' and eligible:require(v and v>T,'guard should not trigger below T')
        z=from_level(p,levels[i],streak,cap(hz),confirm,step if eligible else 0)
        if not coded:
            require(ordinary==decision(p,v,streak,cap(hz),confirm)[0])
            require(z==decision(p,v,streak,cap(hz),confirm,T if eligible else None,step))
        q,streak,kind=z
        applied=i<nsteps-1
        if applied:require(q==periods[i+1],r['case'],i,'wrong action',p,v,streak,q,periods[i+1])
        true_high=levels[i] in 'US'
        events.append(dict(case=r['case'],idx=i+1,end_us=sample_us*(i+1),p=p,slots=scheduled[i],ratio=v if v is not None else '',
                    core=c,mask=format(mask[i],'x') if sample_us==100 else '',low=int(bool(mask[i])) if sample_us==100 else '',
                    level=levels[i],high=int(true_high),kind=kind,streak=streak,
                    requested=q,has_next=int(applied),executed=q-p if applied else '',ordinary=ordinary,
                    pending_ns=next_ns,first_rescheduled_ns=next_ns+q if applied and q!=p else '',
                    first_difference_ns=next_ns+min(q,p) if applied and q!=p else '',
                    fast_effect=int(applied and q!=ordinary),wait_skipped=int(applied and q!=ordinary and streak==1),
                    sample_guard_blocked=int(applied and v is not None and T is not None and v>T and not eligible),
                    fast_free=int(applied and kind=='fast' and q!=p),fast_clamp=int(applied and kind=='fast' and q-p<step),
                    next_low=int(bool(mask[i+1])) if applied and sample_us==100 else ''))
    e=events[:-1]
    info=dict(case=r['case'],mode=mode,mean_period=st.mean(periods),pmin=min(periods),pmax=max(periods),
         **counts,high=sum(z['high'] for z in e),pending=sum(z['kind']=='pending' for z in e),
         high_no_low=sum(z['high'] and not z['low'] for z in e) if sample_us==100 else '',
         low_no_high=sum(z['low'] and not z['high'] for z in e) if sample_us==100 else '',
         low_next_no_high=sum(z['next_low'] and not z['high'] for z in e) if sample_us==100 else '',
         covered_130=sum(v is not None and v>1.3 for v in wait[:-1]) if not coded else '',
         above_T=levels[:-1].count('S') if coded else sum(v is not None and v>threshold for v in wait[:-1]) if threshold else '',
         fast=sum(z['kind']=='fast' for z in e),fast_moves=sum(z['fast_free'] for z in e),
         fast_effect=sum(z['fast_effect'] for z in e),skipped=sum(z['wait_skipped'] for z in e),
         fast_clamp=sum(z['fast_clamp'] for z in e),all_missing=levels.count('M'),
         **{f'dom{j}':core.count(str(j)) for j in range(4)})
    return periods,info,events

def time_labels(dwell,first1=None,first3=None):
    # Use the half-open interval [start,end) for nominal CPU states.
    # first1/3 give the first streaming start, avoiding invented negative switch times.
    def state(t,first):
        j=(t-first)//dwell
        return 'M' if j%2==0 else 'C'
    for a in range(0,40000,100):
        tag=''
        for first in (first1,first3):
            first=dwell if first is None else first
            left=state(a,first)
            tag+=left if left==state(a+99,first) else 'X'
        yield tag

def by_phase(name,periods,masks,dwell,first1=None,first3=None):
    stages=list(time_labels(dwell,first1,first3))
    require(len(stages)==len(periods)==len(masks)==400)
    for tag in sorted(set(stages)):
        u=[idx for idx,v in enumerate(stages) if v==tag]
        counts=mask_stats([masks[i] for i in u])
        yield dict(case=name,state13=tag,n=len(u),low=counts['low'],corelow=counts['corelow'],
                   **{f'low{i}':counts[f'low{i}'] for i in range(4)},mean_period=st.mean(periods[i] for i in u))

def test():
    require([cap(x) for x in (75,90)]==[68,56])
    require([due(x) for x in (75,90)]==[3240,3888])
    require(Counter(time_labels(100))=={'CC':200,'MM':200})
    require(Counter(time_labels(500,50,50))=={'XX':80,'CC':160,'MM':160})
    require(Counter(time_labels(500,50,300))=={'XC':40,'XM':40,'CC':80,'MM':80,'MC':80,'CM':80})
    for w in (100,500,5000):
        cases=responses([24]*400,w,68)
        require(len(cases)==40000//w-1 and direction_summary(cases)['timely']==0)
    def sample(w):
        return dict(case=str(w),mode='c2',phase_us=w,periods='|'.join(['24']*400),
           max_wait='|'.join(['1.12','1.13','1.2','1.4']+['']*395+['7']),cores='0123'+'-'*395+'3')
    T,rank,eligible=select_threshold([sample(v) for v in [100,500,5000]])
    require(T==1.4 and len(eligible)==9 and rank==9)
    print('Phase labels, limits, due lines and terminal decision exclusion passed.')

if __name__=='__main__':test()
