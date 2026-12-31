"""Diagnostic only. Past decision signals and realized next widths. No candidate generation."""
from contrastD import *
import math
from statistics import median
def analyze():
    S={x['case']:x for x in rows(T/'summary.csv')}
    counts=[];focus=[];pressure=[];trans=[];prefix={}
    for name,w in groups():
        m=S[name];role=m['role']
        if role=='U':continue
        c=Counter()
        for a,b in zip(w[4:],w[5:]):
            matched=[i for i in range(4) if a['R%d0'%i]!=NA and max(Fraction(a['R%d%d'%(i,j)]) for j in (0,1))>Fraction(17,20)]
            info=[(int(a['reads%d'%i]),int(a['targets%d'%i]),int(a['cpu%d_inst'%i])) for i in matched]
            if not int(a['p_mask']):state='missing'
            elif not matched:state='low_p'
            elif any(I and (r>=1024 or r>=256 and t>=1536) for r,t,I in info):state='dense'
            elif all(I and not (r or t) for r,t,I in info):state='zero'
            elif all(I and (not (r or t) or 32<=r<800 and 32<=t<1024 and 125*r<=3*I) for r,t,I in info):state='low_nonzero'
            else:state='other'
            wid=int(b['width'])
            c[state]+=1
            c['no_inst']+=int(any(not I for r,t,I in info))
            c['zero_low']+=int(state=='zero' and b['mask']!='0')
            c['nonzero_low']+=int(state=='low_nonzero' and b['mask']!='0')
            c['dense_low']+=int(state=='dense' and b['mask']!='0')
            c['overlap_open']+=int(matched!=[] and not wid)
            c['nonzero_open']+=int(state=='low_nonzero' and not wid)
            if m['group']=='dual' or role.startswith('Zero') or (m['group']=='phase' and role=='Joint'):
                focus.append(dict(case=name,k=a['slice'],j=b['slice'],branch=state,matched=sum(1<<i for i in matched),P=a['P'],
                    reads0=a['reads0'],targets0=a['targets0'],inst0=a['cpu0_inst'],reads2=a['reads2'],targets2=a['targets2'],inst2=a['cpu2_inst'],
                    w=wid,first_block=b['first_block_tick'],blocked=b['blocked'],phase_sample=a['cpu0_state'],phase_action=b['cpu0_state'],mask=b['mask']))
        counts.append(dict(case=name,**{k:c[k] for k in ('missing','low_p','zero','low_nonzero','other','dense','no_inst','overlap_open','nonzero_open','zero_low','nonzero_low','dense_low')},
            changes=m['width_changes'],low=m['low_slices']))
        ps=defaultdict(Counter)
        for z in rows(Path('pressureD')/(name+'.csv.gz')):
            key=z['src']+'_'+z['rw']
            if key not in ('cpu0.data_R','cpu2.data_R','writebacks_W') and not z['src'].startswith('npu'):continue
            where=z['src'] if z['src'].startswith('npu') else {'cpu0.data':'c0','cpu2.data':'c2','writebacks':'wb'}[z['src']]
            for k in ('total','hit','closed','conflict','wait_select_ps','wait_command_ps','wait_end_ps'):
                ps[where][k]+=int(z[k])
        pr=dict(case=name)
        for k in ('c0','c2','npu0','npu1','wb'):
            ct=ps[k]['total']
            vals={k+'_n':ct,k+'_conflict':ps[k]['conflict'],k+'_conflict_per_k':ratio(1000*ps[k]['conflict'],ct)}
            vals.update({k+'_'+stat+'_ns':ratio(ps[k]['wait_'+stat+'_ps']/1000,ct) for stat in ['select','command','end']})
            pr.update(vals)
        for q in (0,2):
            den=sumi(w,f'cpu{q}_targets')
            pr.update({f'c{q}_targets':den,f'c{q}_l1d_ns':ratio(sumi(w,f'cpu{q}_target_ticks')/1000,den)})
        pressure.append(pr)
    write('pressure',pressure);write('branches',counts)
    with gzip.open(T/'branch_detail.csv.gz','wt',encoding='utf8',newline='') as g:
        writer=csv.DictWriter(g,fieldnames=list(focus[0]),lineterminator='\n');writer.writeheader();writer.writerows(focus)
if __name__=='__main__':analyze()
