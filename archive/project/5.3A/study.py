"""Offline labels and fixed thresholds. Nothing here interacts with the simulator."""
from common import *
from prepare import score,choose,build
from itertools import groupby
from types import SimpleNamespace
from collections import namedtuple
def fmt(n):return f'{n/100:.2f}'
def prob(a,n):return a/n if n else NA
def ratio(x):return float(x) if x is not None else NA
def roc(meta,N,lost,ty,fy,fn,tn):
    ok=ty+fy+fn+tn
    assert ok<=N and 0<=lost<=N-ok
    return dict(**meta,total=N,valid=ok,missing=N-ok,miss_low=lost,coverage=prob(ok,N),alarms=ty+fy,low=ty+fn,
                tp=ty,fp=fy,fn=fn,tn=tn,precision=prob(ty,ty+fy),recall=prob(ty,ty+fn),fpr=prob(fy,fy+tn),
                risk_all=prob(ty+fn+lost,N),risk_valid=prob(ty+fn,ok),risk_alarm=prob(ty,ty+fy),
                risk_no_alarm=prob(fn,fn+tn),recall_with_abstentions=prob(ty,ty+fn+lost))
def matrix(meta,idx,target,pred):
    ty=fy=fn=tn=lost=0
    for j in idx:
        y=target[j];a=pred[j]
        assert y in (0,1)
        if a is None:lost+=y
        elif a:ty+=y;fy+=1-y
        else:fn+=y;tn+=1-y
    return roc(meta,len(idx),lost,ty,fy,fn,tn)
def groups(rows):
    groups=defaultdict(list)
    for k,r in enumerate(rows):
        hz=str(r['hz'])
        s=r['layout']+str(r['phase_us'])
        tag=[('total','all'),('hz',hz),('cohort',r['cohort']),('input',r['input']),('case',r['case']),
             ('timing',hz+'_'+s),('layout',hz+'_'+r['layout']),('phase_us',hz+'_'+str(r['phase_us'])),
             ('period',hz+'_p'+str(r['period'])),('addr',hz+'_'+r['addr'])]
        for label in tag:groups[label].append(k)
    return groups
def cut(idx,r):
    future=[i for i in idx if r[i]['idx']<400]
    return dict(same=idx,same399=future,next=future,onset=[i for i in future if not r[i]['y']],persistent=[i for i in future if r[i]['y']])
def below(series,low):
    out=[];run=0
    for k,x in enumerate(series):
        if k%400==0:run=0
        run=run+1 if x is not None and 100*x.numerator<low*x.denominator else 0
        out.append(run)
    return out
def above(series,high):
    return [None if x is None else int(100*x.numerator>high*x.denominator) for x in series]
def recovery(meta,idx,series,streak,rep,y,y1,common=None):
    ns=ns0=nl=nl0=nel=nlost=lost0=good=kept=ow=0
    valid=0
    for k in idx:
        if k%400+1>=rep:
            nel+=1
            if (common is not None and not common[k]) or any(series[k-z] is None for z in range(rep)): continue
            valid+=1
            if streak[k]>=rep:
                ns+=1;nl+=y1[k]
                if not y[k]:ns0+=1;nl0+=y1[k]
                else:ow+=y1[k]
    return dict(**meta,repeat=rep,decisions=len(idx),history_available=nel,valid_history=valid,missing_history=nel-valid,rule_opportunities=ns,
                withheld=len(idx)-ns,subsequent_low=nl,risk=prob(nl,ns),normal_opportunities=ns0,subsequent_onset=nl0,onset_risk=prob(nl0,ns0),
                already_low_opportunities=ns-ns0,subsequent_still_low=ow,normal_then_normal=ns0-nl0,following_ok=ns-nl)
def series(windows):
    out={};leads={};N=len(windows)
    for name,min_n,cores,width in [('nonempty',1,range(4),1),('m8',8,range(4),1),('m32',32,range(4),1),('m128',128,range(4),1),
            ('pointer32',32,[0,2],1),('stream32',32,[1,3],1),('trailing3',32,range(4),3)]+[('cpu'+str(i),32,[i],1) for i in range(4)]:
        v=[];a=[]
        for k,r in enumerate(windows):
            if r['idx']<width:v.append(None);a.append(None);continue
            if width==1:
                ns=[r['cpu%d_targets'%i] for i in range(4)]
                ss=[score(ns[i],r['cpu%d_wait'%i],i) for i in range(4)]
            else:
                assert windows[k-2]['case']==r['case']
                ns=[sum(windows[k-q]['cpu%d_targets'%i] for q in range(width)) for i in range(4)]
                ss=[score(ns[i],sum(windows[k-q]['cpu%d_wait'%i] for q in range(width)),i) for i in range(4)]
            val,core=choose(ss,ns,min_n,cores)
            v.append(val);a.append(core)
            if name=='m32':
                assert ratio(val)==r['score'] and (core if core is not None else NA)==r['leader']
        out[name]=v;leads[name]=a
    return out,leads

def main_report(windows,t,dest):
    y=[r['y'] for r in windows];y1=[r['next_y'] for r in windows]
    sig=t['m32'];pred=above(sig,112);st=below(sig,105)
    assert [r['low_streak'] for r in windows]==st
    assert [r['alarm'] for r in windows]==[v if v is not None else NA for v in pred]
    g=groups(windows);split={grp:cut(ii,windows) for grp,ii in g.items()}
    diag=[];lowrows=[];brief=[];fixed=[];lm={}
    for (level,name),reg in split.items():
        meta=dict(level=level,group=name)
        for task,idx in reg.items():
            tar=y if task.startswith('same') else y1
            q=matrix(dict(**meta,task=task,method='S32'),idx,tar,pred)
            diag.append(q);lm[level,name,task]=q
            if task not in ('next','onset','persistent'):continue
            # Both offline comparators see exactly the eligible decision points used for S.
            p=[None if a is None else y[j] for j,a in enumerate(pred)]
            diag.append(matrix(dict(**meta,task=task,method='carry_Y'),idx,tar,p))
            by=defaultdict(Counter)
            for j in idx:
                if pred[j] is None: continue
                z=by[windows[j]['input']];z['n']+=1;z['pos']+=tar[j]
                z['alarm']+=pred[j];z['hit']+=tar[j]*pred[j]
            expected=sum(z['alarm']*z['pos']/z['n'] for z in by.values())
            sq=sum(z['pos']*(z['n']-z['pos'])/z['n'] for z in by.values())
            fixed.append(dict(**meta,task=task,inputs=len(by),n=q['valid'],low=q['low'],alarms=q['alarms'],hits=q['tp'],
                unconditional=q['risk_valid'],expected_hits_constant_input_risk=expected if by else NA,
                risk_constant_at_alarm=prob(expected,q['alarms']),risk_at_alarm=q['precision'],within_input_lift_pp=100*(q['tp']-expected)/q['alarms'] if q['alarms'] else NA,
                brier_constant_oracle=prob(sq,q['valid']),error_rate_binary_S=prob(q['fp']+q['fn'],q['valid']),
                error_rate_binary_carry=prob(diag[-1]['fp']+diag[-1]['fn'],q['valid'])))
        lr={}
        for rep in [1,2,3]:
            v=recovery(meta,reg['next'],sig,st,rep,y,y1)
            lr[rep]=v;lowrows.append(v)
        if level=='case':
            row=windows[reg['same'][0]];q=lm[level,name,'next'];h=lm[level,name,'onset']
            ri=dict(case=name,low=sum(y[j] for j in reg['same']),valid=q['valid'],missing=q['missing'],tp=q['tp'],fp=q['fp'],fn=q['fn'],tn=q['tn'],
                onsets=h['low'],hits=h['tp'])
            ri.update({s+str(rep):lr[rep][z] for rep in (1,2,3) for s,z in [('n','rule_opportunities'),('y','subsequent_low')]})
            brief.append(ri)
    write(dest/'metrics.csv',diag);write(dest/'recovery.csv',lowrows);write(dest/'constant_risk.csv',fixed)
    write(dest/'compact.csv',brief)
    write(dest/'overview.csv',[r for r in diag if r['level'] in ('total','hz','cohort')])
    write(dest/'input_metrics.csv',[r for r in diag if r['level']=='input'])
    return split,y,y1

def sensitivity(dest,t,split,y,y1):
    # Reuse whole histories, never bridge runs. For low tests require the entire triggering history to be comparable.
    high=[];low=[];common=[];common_l=[]
    candidates=('nonempty','m8','m32','m128','pointer32','stream32','trailing3')
    scopes={k:v for k,v in split.items() if k[0] in ('total','cohort','hz','input','timing','case')}
    for name,seq in t.items():
        for hi in ([106,109,112,115,118,121] if name in ('m8','m32','m128') else [112]):
            pred=above(seq,hi)
            for (level,group),q in scopes.items():
                for task in ('same','next','onset'):
                    idx=q[task]
                    high.append(matrix(dict(level=level,group=group,model=name,H=fmt(hi),task=task),idx,y if task=='same' else y1,pred))
        for lo in ([100,102,105,108,111] if name in ('m8','m32','m128') else [105]):
            st=below(seq,lo)
            for (level,group),q in scopes.items():
                for rep in (1,2,3):
                    low.append(recovery(dict(level=level,group=group,model=name,L=fmt(lo)),q['next'],seq,st,rep,y,y1))
    preds={m:above(t[m],112) for m in t};streaks={m:below(t[m],105) for m in t}
    pools={'all_methods':candidates,'main_and_3win':('m32','trailing3'),'min_count':('m8','m32','m128')}
    for name in ('pointer32','stream32','nonempty','cpu0','cpu1','cpu2','cpu3'):pools['main_and_'+name]=('m32',name)
    for pool,subset in pools.items():
        ok=[all(t[model][j] is not None for model in subset) for j in range(len(y))]
        okhist={n:[j%400+1>=n and all(ok[j-i] for i in range(n)) for j in range(len(y))] for n in (1,2,3)}
        for (level,group),q in scopes.items():
            if level=='case': continue
            for task in ('same','next','onset'):
                idx=[j for j in q[task] if ok[j]]
                for m in subset:
                    common.append(matrix(dict(level=level,group=group,pool=pool,model=m,task=task,pre_filter=len(q[task])),idx,y if task=='same' else y1,preds[m]))
            for rep in (1,2,3):
                for m in subset:
                    common_l.append(recovery(dict(level=level,group=group,pool=pool,model=m),q['next'],t[m],streaks[m],rep,y,y1,okhist[rep]))
    write(dest/'high_sensitivity.csv',high);write(dest/'low_sensitivity.csv',low)
    write(dest/'common_high.csv',common);write(dest/'common_low.csv',common_l)
def run(dest=T):
    w=build(dest)
    t,leads=series(w)
    split,y,y1=main_report(w,t,dest)
    print('thresholds for',len(w),'windows and',len(split),'scopes')
    sensitivity(dest,t,split,y,y1)
    print('PASS own eligibility and pairwise/all-model common supports')
    from detail import details
    details(w,t,leads,split,y,y1,dest)
if __name__=='__main__':run()
