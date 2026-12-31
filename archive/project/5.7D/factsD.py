"""Recompute descriptive facts used in the text, no simulated estimates."""
from offlineD import *
from statistics import median
T=Path('tables'); S=keyed(T/'summary.csv')
def tab(k):return list(read(T/(k+'.csv')))
def cols(seq,names):
    print(names)
    for v in seq:
        print(' '.join(v[k] if len(v[k])<11 or k in ('case','input','gains','losses','common_fail','failed','group','role') else v[k][:8] for k in names.split()))
cols((x for x in tab('coverage') if x['group']=='all'),'role pass20 pass40 pass80 pass_unlimited worst_low max_gap_us failed')
cols((x for x in tab('aggregate') if x['group']=='all' or x['group']=='phase' and x['ref'] in ('Joint','Boost','Zero12')),'group ref candidate both rescued lost neither tiles_a tiles_b pct max_gap0_us_b max_gap1_us_b')
cols((x for x in tab('transition_groups') if x['program']=='all' and x['role'].startswith('Zero')),'role state times already entered absent median_us maximum wit median_wit_us depart')
cols((x for x in tab('phase_groups') if x['role'].startswith('Zero') or x['role']=='Boost'),'role state n low low0 w0 w4 w12 w20')
q=keyed(T/'pressure.csv');z=keyed(T/'branches.csv')
for key in ('V2-H1-75','I48-H0-XV2-75','V2-H0-XI48-75','V2-H1-90','V2-H0-XI48-90'):
    out=[]
    for role in ('P12','P16','P20','Zero12','Zero20'):
        r=S[key+'-'+role];p=q[r['case']]
        out.append((role,int(r['low_slices']),int(r['pass40']),int(r['tiles']),int(r['npu0_requests'])+int(r['npu1_requests']),round(float(p['c0_select_ns']),2),round(float(p['c2_select_ns']),2),int(z[r['case']]['dense'])))
    print(key,out)
cols((x for x in tab('dual') if S[x['case']]['role']=='Zero20'),'case both dense0 dense2 quiet0 quiet2 low0 low2 low_slices')
for role in ['Zero12','Zero20','Joint','Boost']:
    for group in ('chain','stream','dual','phase','heavy'):
        a=[x for x in S.values() if x['role']==role and x['group']==group]
        if a:print(role,group,'pass',sumint(a,'pass40'),'zero/nonzero/dense',*(sum(int(z[v['case']][k]) for v in a) for k in ('zero','low_nonzero','dense')),'gap max',*(max(float(v[k]) for v in a) for k in ['max_gap0_us','max_gap1_us']))
print('same-schedule sets',len(tab('identical')))
cols((x for x in tab('same_prefix') if x['ref']=='Joint' and int(x['different_widths'])),'input same_prefix different_widths changed_raw_windows')
for role in ['Zero12','Zero20']:
    f=[q for q in S.values() if q['role']==role and q['group']!='heavy']
    for k in ['cpu0_ratio','cpu1_ratio','cpu2_ratio','cpu3_ratio']:
        z1=min(f,key=lambda a:float(a[k]));print(k,z1['case'],z1[k])
    print('witnessed changes',role,'inputs with identical grant counts/nonidentical vs Boost',sum(int(q['grants'])==int(S[q['input']+'-Boost']['grants']) for q in f))
print('cases with any new low scores by role')
for role in ('Zero12','Zero20'):
    rows=[x for x in tab('paired') if x['group']=='all' and x['candidate']==role and x['ref'] in ('Boost','Joint','Zero12')]
    for ref in sorted(set(x['ref'] for x in rows)):
        v=[int(x['d_low']) for x in rows if x['ref']==ref]
        print(role,ref,sum(i<0 for i in v),sum(i==0 for i in v),sum(i>0 for i in v))
