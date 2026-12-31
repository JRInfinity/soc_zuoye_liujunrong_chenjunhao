"""Per-window transfer, independent-reference ambiguity, and dosage-aware comparisons for 4.4A."""
from checks import *
from sources import sign,TOLS,ARMS
from probes import floatrow
from fractions import Fraction
from statistics import mean,median

def grants(x):
    return int(x['n0'])+int(x['n1'])

def provenance(rows):
    for pair,sample in group(rows,'input','t').items():
        i,t=pair
        arms=indexed(sample,'arm')
        require(set(arms)==set(ARMS))
        a=arms['a']
        require(grants(a)>0 and grants(arms['b01'])==0)
        for src in (0,1):
            peer=1-src
            stopped,kept='n'+str(src),'n'+str(peer)
            b,r=arms['b'+str(src)],arms['r'+str(src)]
            require(int(b[stopped])==int(r[stopped])==0)
            lost=int(a[stopped])
            comp=int(r[kept])-int(a[kept])
            saved=grants(r)-grants(b)
            require(int(r['replaced'])<=int(r[kept]))
            require(grants(r)-grants(a)==comp-lost)
            require(saved==int(b['forced_idle'])-int(r['forced_idle'])+int(b['natural_idle'])-int(r['natural_idle'])
                    +int(b['video'])-int(r['video']))
            yield dict(input=i,t=int(t),suspended=src,peer=peer,normal_grants=grants(a),normal_peer=int(a[kept]),
                   blocked_device_normal=lost,no_borrow=grants(b),allow_borrow=grants(r),forced_no=int(b['forced_idle']),
                   forced_allow=int(r['forced_idle']),borrowed_slots=int(r['replaced']),peer_delta_vs_A=comp,
                   peer_delta_vs_no=saved,net_allow_minus_A=grants(r)-grants(a),
                   net_no_minus_A=grants(b)-grants(a),kept_pct=100*grants(r)/grants(a),
                   net_fraction_of_lost=comp/lost if lost else '',different_candidate_count=int(int(r['replaced'])!=comp),
                   gated_residual_no=int(b['residual']),gated_residual_allow=int(r['residual']))

def summary(transfers):
    for key,rows in group(transfers,'input','suspended').items():
        lost=sum(r['blocked_device_normal'] for r in rows)
        base=sum(r['normal_grants'] for r in rows)
        yield dict(input=key[0],suspended=key[1],n=len(rows),
             **{k:sum(r[k] for r in rows) for k in ('normal_grants','no_borrow','allow_borrow',
                    'normal_peer','blocked_device_normal','peer_delta_vs_A','peer_delta_vs_no','borrowed_slots',
                    'different_candidate_count','gated_residual_no','gated_residual_allow')},
             no_percent=100*sum(r['no_borrow'] for r in rows)/base,allow_percent=100*sum(r['allow_borrow'] for r in rows)/base,
             exact_total=sum(r['net_allow_minus_A']==0 for r in rows),
             exact_peer=sum(r['peer_delta_vs_A']==r['blocked_device_normal'] for r in rows),
             lower_kept=min(r['kept_pct'] for r in rows),upper_kept=max(r['kept_pct'] for r in rows),
             substituted_fraction=sum(r['peer_delta_vs_A'] for r in rows)/lost if lost else '')

def paired_effects(effects,table):
    by_condition=indexed([r for r in effects if r['w']==100],'input','t','cpu','policy')
    single=indexed([r for r in table if r['w']=='100'],'input','t','cpu')
    for (name,tt,cc),r in single.items():
        t,c=int(tt),int(cc)
        left,right=[by_condition[name,t,c,policy] for policy in ('leave','borrow')]
        if not int(r['u']):continue
        for i in (0,1):
            delta=right['G'+str(i)]-left['G'+str(i)]
            require(delta==Fraction(int(r['r'+str(i)])-int(r['b'+str(i)]),int(r['u'])))
            yield dict(input=name,t=t,cpu=c,blocked=i,G_no=left['G'+str(i)],G_borrow=right['G'+str(i)],
                    delta=delta,without_choice=sign(left['X']),with_choice=sign(right['X']),
                    direction_different=int(sign(left['X'])!=sign(right['X'])))

def penalty(events):
    rows=[x for x in events if x['band_pct']==1]
    for key,z in group(rows,'input','policy','method').items():
        summary=Counter(x['decision'] for x in z)
        selected=sum(summary[i] for i in ('agree','opposite','inconclusive'))
        late_clear=sum(summary[i] for i in ('agree','opposite','abstain'))
        among=summary['agree']+summary['opposite']
        losses=[x['regret_with_abstain'] for x in z if x['regret_with_abstain'] is not None]
        yield dict(zip(('input','policy','method'),key),n=len(z),overlapped=sum(x['overlap_us']>0 for x in z),
                   selected=selected,later_has_direction=late_clear,both_clear=among,
                   **{f:summary[f] for f in ('agree','opposite','inconclusive','abstain','both_tied','invalid')},
                   agree_if_both_clear=summary['agree']/among if among else '',
                   relative_to_later_clear=summary['agree']/late_clear if late_clear else '',
                   overall_gain_loss_pp=100*mean(losses) if losses else None,
                   max_gain_loss_pp=100*max(losses) if losses else None)

def relations(effect):
    for key,group1 in group([x for x in effect if x['w']==100],'input','policy').items():
        for cpuclass,cpus in [('pointer',(0,2)),('switch',(1,3)),('all',(0,1,2,3))]:
            vs=[v for v in group1 if v['cpu'] in cpus and v['X'] is not None]
            require(vs)
            q=Counter(sign(x['X']) for x in vs)
            pp=lambda col:100*mean(x[col] for x in vs)
            yield dict(input=key[0],policy=key[1],cores=cpuclass,n=len(vs),favor0=q['0'],favor1=q['1'],tied=q['tie'],
                neither=sum(x['neither'] for x in vs),mean_G0_pp=pp('G0'),mean_G1_pp=pp('G1'),mean_joint_pp=pp('G01'),
                mean_interaction_pp=pp('interaction'),mean_abs_interaction_pp=100*mean(abs(x['interaction']) for x in vs),
                min_interaction_pp=100*min(x['interaction'] for x in vs),max_interaction_pp=100*max(x['interaction'] for x in vs),
                mean_abs_X_pp=100*mean(abs(x['X']) for x in vs),max_abs_X_pp=100*max(abs(x['X']) for x in vs))

def generate(effects,projection):
    transfer=list(provenance(load('44A/dose.csv')))
    avg=list(summary(transfer))
    paired=list(paired_effects(effects,load('44A/paired.csv')))
    diag=list(penalty(projection))
    direction=list(relations(effects))
    require(len(transfer)==48 and len(avg)==4 and len(paired)==192)
    emit('44A/实际补位与正常流量差.csv',transfer)
    emit('44A/实际补位汇总.csv',avg)
    emit('44A/补位对每颗核心的影响.csv',map(floatrow,paired))
    emit('44A/方向判断的分母.csv',map(floatrow,diag))
    emit('44A/单源方向和非线性按工作分组.csv',map(floatrow,direction))
    print('4.4A source role and total transfer checks:',len(transfer),len(paired))
    return transfer,avg,paired,diag,direction
