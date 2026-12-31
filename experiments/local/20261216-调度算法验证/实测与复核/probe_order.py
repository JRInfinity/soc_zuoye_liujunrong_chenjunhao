"""4.4C descriptive order check, derived after inspecting outcomes. No labels affect the policy."""
from checks import *
from directed import raw_fields,pick_active,INPUTS
from statistics import median
from fractions import Fraction

def evaluate():
    logs=indexed(load(OUT/'44C/active逐周期判定.csv'),'case','k')
    votes=load('44C/active_votes.csv')
    rows=[]
    for r in votes:
        t=logs[r['case'],r['k']]
        condition=t['condition']
        seed,hz,addr=INPUTS[condition]
        if addr=='O':continue
        pos=int(addr[-1]=='s')
        first=int(r['k'])%2
        require(first==int(t['first']))
        counts=raw_fields(r['c0'],8)
        choice,e0,e1=pick_active(counts)
        require(choice==t['vote'][0] and None not in (e0,e1))
        require(r['choice']==t['choice']==choice)
        p,q=(e0,e1) if pos==0 else (e1,e0)
        a,b=(counts[:4],counts[4:]) if pos==0 else (counts[4:],counts[:4])
        for measured,block in ((p,a),(q,b)):
            require(min(block[:2])>0 and min(block[2:])>=32)
            require(measured==Fraction(block[1]-block[0],block[1]))
        require((choice==str(pos))==(20*p>=1 and 100*(p-q)>1))
        require((choice==str(1-pos))==(20*q>=1 and 100*(q-p)>1))
        require(int(r['res'+str(first)])==0)
        rows.append(dict(condition=condition,case=r['case'],series=addr[:2],seed=seed,hz=hz,
                    k=int(r['k']),ownerP=pos,first=first,P_first=int(first==pos),
                    preP=a[0],postP=a[1],preQ=b[0],postQ=b[1],
                    EP_pct=float(100*p),EQ_pct=float(100*q),diff_pp=float(100*(p-q)),
                    P_nonpositive=int(p<=0),P_floor=int(20*p>=1),P_lead=int(100*(p-q)>1),
                    vote=t['vote'],choice=choice,chooseP=int(choice==str(pos)),
                    chooseQ=int(choice==str(1-pos)),alt=int(choice=='a'),
                    residualP=int(r['res'+str(pos)]),residualQ=int(r['res'+str(1-pos)])))
    require(len(rows)==640 and len(indexed(rows,'case','k'))==640)
    rows.sort(key=lambda t:(t['case'],t['k']))
    out=[]
    for keys in (['series','P_first'],['series','P_first','seed','hz','ownerP']):
        for label,part in sorted(group(rows,*keys).items()):
            require(len(part)==(160 if len(keys)==2 else 20))
            totals={k:sum(r[k] for r in part) for k in ('P_nonpositive','P_floor','P_lead','chooseP','chooseQ','alt','residualP','residualQ')}
            require(totals['chooseP']+totals['chooseQ']+totals['alt']==len(part))
            out.append(dict(series=label[0],P_first=label[1],seed=label[2] if len(label)>2 else '',
                     hz=label[3] if len(label)>2 else '',ownerP=label[4] if len(label)>2 else '',
                     n=len(part),EP_med=median(r['EP_pct'] for r in part),
                     EQ_med=median(r['EQ_pct'] for r in part),EP_min=min(r['EP_pct'] for r in part),
                     EP_max=max(r['EP_pct'] for r in part),**totals))
    emit('44C/主动探测按物理页还原的逐次读数.csv',rows)
    emit('44C/先后测量与方向阈值汇总.csv',out)
    return rows,out

if __name__=='__main__':evaluate()
