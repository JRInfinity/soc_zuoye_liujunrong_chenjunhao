from mechanismC import *
from collections import Counter
def r(x):return list(records(T/(x+'.csv')))
def compact(xs,fields):
 for x in xs:print(*[x[f] for f in fields.split()])
m=r('summary');by={q['case']:q for q in m}
compact(r('coverage'),'group role inputs pass20 pass40 pass80 pass_unlimited max_low')
compact(r('aggregate'),'group reference ref_pass new_pass both ref_tiles new_tiles pct')
for v in ['phase','stream','dual']:
 print('low',v,'F40 P40 P12 Boost Joint')
 for u in m:
    if u['role']=='U' and u['group']==v:
        k=u['input'];s=[by[k+'-'+j] for j in ['F40','P40','P12','Boost','Joint']]
        print(k,' '.join(q['low_slices'] for q in s),*[s[-1][z] for z in ('width0','width4','width12','width_changes','tiles')])
for sub in ('compute','stream','mixed'):
 for role in ('F40','P40','P12','Boost','Joint'):
    a=[z for z in r('phase_actual') if z['state']==sub and by[z['case']]['role']==role]
    print(sub,role,*[sumv(a,k) for k in ('n','bad','bad0','w0','w4','w12')])
for sub in ('compute','stream'):
 a=[z for z in r('phase_changes') if z['state']==sub and by[z['case']]['role']=='Joint']
 v=[float(q['delay_us']) for q in a if q['status']=='entered']
 t=[float(q['slot_delay_us']) for q in a if q['slot_delay_us']!=NA]
 print(sub,len(a),Counter(z['status'] for z in a),min(v),median(v),max(v),len(t),median(t) if t else '-',sumv(a,'flips_after_target'))
print('dual')
compact([a for a in r('dual') if a['case'].endswith('Joint')],'case both both_quiet quiet_dense w0 w4 w12')
print('failures',Counter(a['reason'] for a in m if a['role']!='U'))
print('max gaps',[(v,max(float(z['max_gap%d_us'%i]) for z in m for i in (0,1) if z['role']==v))for v in ('F40','P40','P12','Boost','Joint')])
print('masks',len(r('identical_widths')))
