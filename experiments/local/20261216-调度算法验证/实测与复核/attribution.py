"""Reconcile paired effects with pre-period baselines, substitutions and physical service tables."""
from checks import *
from fractions import Fraction
from statistics import mean,median
from probes import relative,floatrow
from sources import TOLS, POLICIES, sign, ARMS,service_summary
from layouts import PAGE, LINE, dec, parse_num, LAYOUTS

def active_sign(rows,pulses):
    ref=indexed(pulses,'input','t','w','cpu')
    for z in rows:
        s=z['input']
        t,w,c=(int(z[k]) for k in ('t','w','cpu'))
        p=ref[s,t,w,c]
        pre=p['a0']
        for policy,keys in POLICIES.items():
            s0,s1=(int(z[k]) for k in keys)
            ei,ej=relative(pre,s0),relative(pre,s1)
            pairX=Fraction(s0-s1,p['u1']) if p['u1'] else None
            diff=None if ei is None or ej is None else ei-ej
            if diff is not None:
                require(diff==Fraction(pre*(s0-s1),s0*s1))
                if pre and pairX is not None:require(sign(diff,0)==sign(pairX,0))
                if pairX is not None:require(diff==pairX*Fraction(pre*p['u1'],s0*s1))
            d0,d1=relative(p['a1'],s0),relative(p['a1'],s1)
            for est,actual in [(ei,d0),(ej,d1)]:
                if None not in (est,actual,p['S']):require(est-actual==p['S']*(1-actual))
            yield floatrow(dict(input=s,t=t,w=w,cpu=c,policy=policy,pre=pre,during_A=p['a1'],u=p['u1'],z0=s0,z1=s1,
                       s=p['S'],e0=ei,e1=ej,d0=d0,d1=d1,diff=diff,X=pairX,
                       e_choice=sign(diff),x_choice=sign(pairX),nominal_cross=p['nominal_cross']))

def effect_groups(records):
    for key,events in group(records,'input','policy','cpu','w').items():
        for band in TOLS:
            votes=Counter(sign(z['X'],band) for z in events)
            sample=[z for z in events if z['X'] is not None]
            entry=dict(zip(('input','policy','cpu','w'),key),band_pp=band,n=len(events),valid=len(sample),
                favor0=votes['0'],favor1=votes['1'],tied=votes['tie'],invalid=votes['na'],
                neither=sum(z['neither'] for z in sample))
            for k in ('G0','G1','G01','X','interaction'):
                q=[z[k] for z in sample]
                for kind,func in [('median',median),('min',min),('max',max),('mean',mean)]:
                    entry[k+'_'+kind+'_pp']=float(100*func(q)) if q else ''
                entry[k+'_negative']=sum(x<0 for x in q)
            yield entry

def bank_table(table,stage):
    keys='input' if stage=='44A' else 'layout'
    expected=('D','V') if stage=='44A' else LAYOUTS
    result=[];overlap=[]
    require(set(group(table,keys))==set(expected),'missing bank inputs')
    for label,group_rows in group(table,keys).items():
        source=group(group_rows,'src')
        require(all(k in source for k in ['c0','c2','n0','n1']),stage,label,list(source))
        by={}
        for src,items in source.items():
            if src not in ('c0','c1','c2','c3','n0','n1','isp','display'):continue
            freq=[0]*16
            for r in items:
                rank,bank=map(int,(r['rank'],r['bank']))
                require(0<=rank<2 and 0<=bank<8)
                n,h,o,c=(int(r[k]) for k in ('total','hit','closed','conflict'))
                require(n==h+o+c and min(h,o,c)>=0)
                freq[rank*8+bank]+=n
            total=sum(freq)
            require(total>0,stage,label,src)
            by[src]=[Fraction(n,total) for n in freq]
            hhi=sum(x*x for x in by[src])
            result.append(dict(condition=label,src=src,total=total,nonempty=sum(n>0 for n in freq),
                 peak_rank=freq.index(max(freq))//8,peak_bank=freq.index(max(freq))%8,
                 peak_share=max(freq)/total,concentration=float(hhi),
                 **{f'rank{j//8}_bank{j%8}':v for j,v in enumerate(freq)}))
        if stage=='44B':
            for j in (0,1):
                require(sum(v>0 for v in by['n'+str(j)])==1,label,j,'unexpected NPU source distribution')
        for i in range(4):
            core='c'+str(i)
            if core not in by:continue
            links=[sum(x*y for x,y in zip(by[core],by['n'+str(j)])) for j in (0,1)]
            h=links[0]-links[1]
            overlap.append(floatrow(dict(condition=label,cpu=i,score0=links[0],score1=links[1],diff=h,
                         direction=sign(h,25))))
    emit(stage+'/正常服务按存储体拆分.csv',result)
    emit(stage+'/正常服务重叠度.csv',overlap)
    return result,overlap

def evaluate_a(records,all_effects):
    rows=load('44A/paired.csv')
    pairs=list(active_sign(rows,records))
    effects=indexed(all_effects,'input','t','w','cpu','policy')
    require(len(effects)==len(pairs)==576)
    for z in pairs:
        r=effects[z['input'],z['t'],z['w'],z['cpu'],z['policy']]
        if r['X'] is not None:eq(r['X'],z['X'],1e-13)
        for field in ('d0','d1'):
            if r[field.upper()] is not None:eq(r[field.upper()],z[field],1e-13)
    emit('44A/单台前后变化和同窗效应.csv',pairs)
    emit('44A/来源方向及交互汇总.csv',effect_groups(all_effects))
    normal,links=bank_table(load('44A/bank_map.csv'),'44A')
    selected=set((s,t,tag) for s,t in group(rows,'input','t') for tag in ARMS)
    actual=group(load('44A/service.csv'),'input','t','arm')
    require(selected==set(actual))
    print('4.4A: exact sign identity and matching interventions',len(pairs),'baseline overlaps',len(links))
    return pairs,normal,links

def maps_cpu(rows,pages,meta):
    d=indexed(rows,'cpu_layout','idx')
    require(set(d)==set(it.product('SH',map(str,range(1024)))))
    devices={(parse_num(z['pa'])//PAGE) for z in pages}
    m=indexed(meta,'layout')
    audit=[];addresses={}
    for name in 'SH':
        mapping=[d[name,str(j)] for j in range(1024)]
        vas=[parse_num(z['va']) for z in mapping]
        physical=[parse_num(z['pa']) for z in mapping]
        require(vas==list(range(vas[0],vas[0]+1024*PAGE,PAGE)) and vas[0]%PAGE==0)
        require(all(z%PAGE==0 and z//PAGE not in devices for z in physical) and len(set(physical))==1024)
        addresses[name]=vas
        counts=Counter(dec(z)[:2] for z in physical)
        rank=parse_num(m['HDn']['rank0'])
        bank=parse_num(m['HDn']['bank0'])
        rows_used=set(dec(p)[:3] for p in physical)
        dev_rows={dec(p*PAGE)[:3] for p in devices}
        require(all(dec(z)[:3]==dec(z+PAGE-LINE)[:3] for z in physical))
        if name=='H':
            require(counts==Counter({(rank,bank):1024}) and not (rows_used&dev_rows))
        else:
            require(counts==Counter({(rank,i):128 for i in range(8)}))
        for (r,b),n in sorted(counts.items()):
            audit.append(dict(layout=name,rank=r,bank=b,pages=n,lines=n*64,total_pages=1024,
                 va_base=hex(vas[0]),unique_rows=sum(k[:2]==(r,b) for k in rows_used),
                 rows_in_common=sum(k[:2]==(r,b) for k in rows_used&dev_rows)))
    require(addresses['H']==addresses['S'])
    return audit

def evaluate_b():
    pages=load('44B/npu_pages.csv')
    meta=load('44B/layouts.csv')
    report=maps_cpu(load('44B/cpu_pages.csv'),pages,meta)
    emit('44B/核0页分布解码.csv',report)
    srv=load('44B/service.csv')
    emit('44B/分源排队和行状态.csv',service_summary(srv))
    normal,links=bank_table(load('44B/bank_map.csv'),'44B')
    for z in normal:
        if z['src'] not in ('n0','n1'):continue
        choices=Counter((int(row['rank']),int(row['bank'])) for row in pages
                        if row['layout']==z['condition'] and row['npu']==z['src'][1])
        require(choices==Counter({(z['peak_rank'],z['peak_bank']):17}),z)
    require(set(group(srv,'input','t','arm'))==set(it.product(LAYOUTS,('1500','6500'),('a','b0','b1','b01'))))
    print('4.4B: checked 2,048 CPU 0 pages, NPU targets and observed service banks across',len(LAYOUTS),'layouts')
    return normal,links

def tests():
    a=dict(input='V',t=50,w=20,cpu=2,a0=96,a1=91,u1=108,S=Fraction(-5,91),nominal_cross=0)
    values=dict(input='V',t='50',w='20',cpu='2',b0='96',b1='92',r0='88',r1='94')
    result=list(active_sign([values],[a]))
    require(result[0]['e_choice']=='0' and result[1]['x_choice']=='1')
    require(result[0]['e0']==0 and result[1]['d0']<0)
    print('Per-source counterfactual signs including a slowdown checked.')
if __name__=='__main__':tests()
