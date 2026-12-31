"""Independent reduction of the desktop's development data. See checks.py for all integer tests."""
from checks import *
from dynamics import *
from compare import compare

def get_masks(items):
    raw=indexed(items,'case')
    out={}
    for k,z in raw.items():
        s=z['low_mask']
        require(len(s)==400,k)
        out[k]=[int(c,16) for c in s]
    return out

def register_threshold(tracks):
    T,rank,points=select_threshold(tracks)
    emit('41/C2选参序列.csv',points)
    receipt=dict(observations=len(tracks)//2*399,eligible=len(points),rank=rank,threshold=repr(T),
        strict_greater=sum(r['gt_T'] for r in points),equal=sum(r['ratio']==T for r in points),
        above_130=sum(r['gt_130'] for r in points),maximum=points[-1]['ratio'],
        origin=points[rank-1]['case'],end_us=points[rank-1]['end_us'],core=points[rank-1]['cpu'])
    print('Selection',receipt)
    emit('41/C3阈值.csv',[receipt])
    return T

def switch_stats(name,per,w,cap_hz,events,start=None,step=100):
    o=(start-w) if start is not None else 0
    rows=[]
    for e in responses(per,w,cap(cap_hz),o,step):
        delay=e['delay_us']
        decision_t=(e['switch_us']+delay) if e['hit'] else None
        actual=(delay+events[decision_t//step-1]['first_rescheduled_ns']/1000) if decision_t else ''
        rows.append(dict(case=name,**e,first_rescheduled_us=actual))
        if e['hit']:
            require(delay<actual<min(w,40000-e['switch_us']),name,actual)
    for state in ('compute','stream','all'):
        subset=[r for r in rows if state=='all' or r['target']==state]
        ready=[r for r in subset if r['complete'] and r['hit'] and not r['saturated']]
        yield rows if state=='all' else [],dict(case=name,state=state,**direction_summary(subset),
            actual_median_us=st.median(v['first_rescheduled_us'] for v in ready) if ready else '')

def process(prefix,items,masks,tracks,T,design,bases=None):
    if not bases:bases={}
    raw=indexed(items,'case')
    full={**bases,**raw}
    output=[]; aggregate=[]; series=[]; state=[]; transit=[]; timing=[]
    nonpure=set(k for k,r in raw.items() if r['mode']!='cpu-only')
    watching=set(k for k,r in raw.items() if r['mode'] not in HEAD)
    require(set(masks).issuperset(nonpure) and set(masks)<=set(raw),'mask coverage')
    require(set(tracks)==watching,'incomplete governors',set(tracks)^watching)
    for k,r in raw.items():
        condition,hz,first1,first3=design(r)
        w=int(r['phase_us'])
        mask=masks.get(k)
        result=check_run(r,full[r['base_case']],mask,hz)
        if not result:continue
        per,info,events=replay(r,tracks.get(k),mask,T,hz)
        output.append(dict(condition=condition,**result))
        state.extend(by_phase(k,per,mask,w,first1,first3))
        if not info:continue
        series.extend(events)
        aggregate.append(info)
        if first1==first3:
            for rows,rec in switch_stats(k,per,w,hz,events,first1):
                transit.extend(rows)
                timing.append(rec)
    require(sum(r['n'] for r in state)==400*len(nonpure))
    require(sum(r['low'] for r in state)==sum(r['low'] for r in output))
    for name,rows in [('逐例指标',output),('相位拆分',state),('动作汇总',aggregate),('决策复算',series),
                      ('相位反应',transit),('响应汇总',timing)]:
        if rows:emit(prefix+'/'+name+'.csv',rows)
    print(prefix,'mixed',len(output),'passes',sum(z['primary'] for z in output),'short target',sum(z['target'] for z in output),
          'replayed',len(series),'max marker lag (ns)',max(int(r['max_switch_error_ps']) for r in raw.values())/1000)
    return output

def design41(r):
    return str(r['phase_us'])+'us',75,None,None

def generate():
    raw=load('41/summary.csv')
    tracks=load('41/governor_tracks.csv')
    require(len(tracks)==6)
    T=register_threshold(tracks)
    require(set(indexed(raw,'mode','phase_us'))==set(it.product(HEAD+('c1','c2'),('100','500','5000'))))
    output=process('41',raw,get_masks(load('41/low_masks.csv')),indexed(tracks,'case'),T,design41)
    compare('41',output)
    return T,raw,output
if __name__=='__main__':generate()
