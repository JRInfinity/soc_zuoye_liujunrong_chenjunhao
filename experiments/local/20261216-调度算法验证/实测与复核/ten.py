"""Full-window and single-pulse matching checks. 10 ms runs must not enter 40 ms rankings."""
from checks import *
from dynamics import due
from fractions import Fraction

def count_loss(mask):
    chunks=[int(x,16) for x in mask]
    require(len(chunks)==100)
    n=sum(bool(x) for x in chunks)
    core=sum(x.bit_count() for x in chunks)
    bycore=[sum((x>>i)&1 for x in chunks) for i in range(4)]
    longest=max(len(list(vals)) if k else 0 for k,vals in it.groupby(chunks,lambda x:x>0))
    require(core==sum(bycore) and longest<=n<=core)
    return n,core,bycore,longest

def verify_row(z,hz,role,counters):
    k=z['case']
    is_cpu=role=='u'
    n,core,bycore,longest=count_loss(z['low_mask'])
    if 'low_core_slices' in z:require(core==int(z['low_core_slices']))
    require(int(z['low_slices'])==n)
    ratios=[float(z['cpu'+str(i)+'_ratio']) for i in range(4)]
    if counters is not None:
        valid=[]
        for i in range(4):
            a,b=[int(counters[f'{prefix}cpu{i}_inst']) for prefix in ('','base_')]
            u,v=[int(counters.get(f'{prefix}cpu{i}_cycles') or 10000000) for prefix in ('','base_')]
            require(u==v==10000000 and b>0 and a>0)
            eq(float(Fraction(a*v,b*u)),ratios[i])
            valid.append(10*a*v>=9*b*u)
        cpu_ok=all(valid)
    else:cpu_ok=min(ratios)>=.9
    if 'min_ipc' in z:eq(min(ratios),z['min_ipc'])
    if all(f in z for f in ('grants','slots','gate_idle','natural_idle')):
        require(int(z['grants'])+int(z['gate_idle'])+int(z['natural_idle'])==int(z['slots']))
        require(int(z['slots'])==(0 if is_cpu else 416667))
    for m in ('isp','display'):
        expected=0 if is_cpu else due(hz,m,10000)
        require(int(z[m+'_due'])==expected,k,m,expected)
    lost=[int(z[m+'_loss']) for m in ('isp','display')]
    tiles=[int(z[f'npu{i}_tiles']) for i in range(2)]
    if is_cpu:
        require(ratios==[1.0]*4 and n==0 and sum(tiles)==0)
        return
    gap=[int(z[f'npu{i}_max_gap_ps'])/1000000 for i in range(2)]
    valid=int(cpu_ok and not any(lost))
    require(int(z['joint_pass'])==valid)
    return dict(case=k,hz=hz,**{f'r{j}':x for j,x in enumerate(ratios)},
                slowest=min(ratios),worst=ratios.index(min(ratios)),low=n,core_low=core,
                **{f'low{j}':v for j,v in enumerate(bycore)},longest=longest,
                n0=tiles[0],n1=tiles[1],tiles=sum(tiles),gap0=gap[0],gap1=gap[1],gap=max(gap),
                lost_isp=lost[0],lost_display=lost[1],primary=valid,short=int(n<=10),
                joint=int(valid and n<=10),integer_counts=int(counters is not None))

def evaluate(stage):
    require(stage in ('43B','44A','44B'))
    src=load(stage+'/summary.csv')
    indexed(src,'case')
    countfile=IN/stage/'additional_counts.csv'
    counter=indexed(load(countfile),'case') if countfile.exists() else {}
    rows=[]
    for r in src:
        k=r['case']
        condition=r.get('input') or r['layout']
        role=(r.get('arm') or r.get('role') or r['kind']).lower()
        z=verify_row(r,90 if condition=='V' else 75,role,counter.get(k,r if 'cpu0_inst' in r else None))
        if z is None:continue
        rows.append(dict(condition=condition,arm=role,t=r.get('t',''),**z))
    if stage=='44A':
        present=set(r['case'] for r in rows)
        for z in load(OUT/'43B/单次干预全窗.csv'):
            arm='b01' if z['arm']=='b' else z['arm']
            if arm not in ('a','b01') or z['case'] in present:continue
            rows.append({**z,'arm':arm})
    emit(stage+'/单次干预全窗.csv',rows)
    print('10ms case records',stage,len(rows),'integer matched',sum(int(x['integer_counts']) for x in rows))
    return rows

def full_cost(stage,rows):
    """Count charges against the same no-pause run, at both timescales, for both engines."""
    require(stage in ('44A','44B'))
    single=stage=='44A'
    observations=load(stage+'/dose.csv')
    timeline=indexed(observations,'input','t','arm')
    details=[]
    for name,part in group(rows,'condition').items():
        book=indexed(part,'arm','t')
        base,=[x for x in part if x['arm']=='a']
        times=sorted({int(x['t']) for x in part if x['arm']!='a'})
        require(len(times)==(12 if single else 2))
        for tick in times:
            t=str(tick)
            reference=timeline[name,t,'a']
            for arm in (('b0','b1','r0','r1','b01') if single else ('b0','b1','b01')):
                x=book[arm,t]
                slot=timeline[name,t,arm]
                record=dict(condition=name,t=t,arm=arm,case=x['case'],base=base['case'],
                    primary=x['primary'],joint=x['joint'],low=x['low'],low_delta=int(x['low'])-int(base['low']),
                    maxgap_us=x['gap'],normal_maxgap_us=base['gap'])
                for i in (0,1):
                    col='n'+str(i)
                    delta=int(x[col])-int(base[col])
                    add=int(slot[col])-int(reference[col])
                    record.update({col+'_grant_delta_100us':add,col+'_tiles_delta_10ms':delta,col+'_gap_us':x['gap'+str(i)]})
                    metric='tiles'+str(i)
                    if metric in slot:
                        d=int(slot[metric])-int(reference[metric])
                        record.update({col+'_tiles_delta_100us':d,col+'_tiles_delta_outside_100us':delta-d})
                record['total_delta_10ms']=int(x['tiles'])-int(base['tiles'])
                require(record['total_delta_10ms']==sum(record[f'n{i}_tiles_delta_10ms'] for i in (0,1)))
                details.append(record)
    profiles=[]
    for (c,arm),points in group(details,'condition','arm').items():
        p=dict(condition=c,arm=arm,n=len(points),primary=sum(int(x['primary']) for x in points),
               joint=sum(int(x['joint']) for x in points))
        for metric in ('low','low_delta','maxgap_us','n0_tiles_delta_10ms','n1_tiles_delta_10ms','total_delta_10ms'):
            values=[float(x[metric]) if metric=='maxgap_us' else int(x[metric]) for x in points]
            p.update({metric+'_min':min(values),metric+'_max':max(values)})
        profiles.append(p)
    require(len(details)==(120 if single else 72))
    emit(stage+'/相对正常运行的逐台成本.csv',details)
    emit(stage+'/单次干预成本范围.csv',profiles)
    return details,profiles

def test():
    n,core,bycore,l=count_loss('0170'+'0'*92+'10fa')
    require(n==5 and core==11 and bycore==[4,3,2,2] and l==2)
if __name__=='__main__':evaluate('43B')
