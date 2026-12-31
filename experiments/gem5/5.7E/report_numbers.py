"""Short derived facts for the report. Reads only actual measured tables."""
from offlineE import *
from statistics import median
os.chdir(ROOT)
T=Path('tables')
S=keyed(T/'summary.csv');M=keyed(T/'new_summary.csv')
def f(x):return round(float(x),5)
def choose(table,tests):
    return [x for x in read(T/(table+'.csv')) if all(x[k] in v.split() for k,v in tests.items())]
def values(table,columns,**tests):
    subset=choose(table,tests)
    print(table,columns)
    for x in subset:print(' '.join(x[k] for k in columns.split()))
values('coverage','group role n pass20 pass40 pass80 pass_unlimited worst_low worst_core longest_low max_gap_us',group='all')
values('coverage','group n pass20 pass40 worst_low longest_low max_gap_us',role='Multi12')
values('aggregate','ref both rescued lost neither tiles_a tiles_b pct npu0_tiles_a npu0_tiles_b npu1_tiles_a npu1_tiles_b max_gap0_us_a max_gap1_us_a max_gap0_us_b max_gap1_us_b',group='all')
values('aggregate','group ref both tiles_a tiles_b pct',group='dual chain phase stream',ref='Zero20 P12')
values('common_work','ref cpu unit common a b delta percent improved worse',ref='Zero20 P12')
values('per_input','input matched2 active2 dense branch12 no_match first_diff changed different_grant_windows rescued_windows new_low_windows dgrant dblocked',group='dual')
values('edge_effect','input mask_diff_4us service_diff_4us mask_first_us service_start_us service_end_us')
values('dual_verdict','input old_low_slices new_low_slices old_tiles new_tiles old_useful new_useful old_useful2 new_useful2')
def sums(tab,keys):
    print(' '.join(k+'='+str(sumint(tab,k)) for k in keys.split()))
sums(list(M.values()),'width0 width4 width12 width20 gate_idle width_changes')
for r in ('Multi12','P12','Zero20'):
    for s in ('compute','stream','mixed'):
        q=choose('phase',dict(state=s,role=r))
        print(r,s,end=' ');sums(q,'n low low0 w0 w4 w12 w20 tiles0 tiles1')
for s in ('compute','stream'):
    t=choose('transitions',dict(state=s,role='Multi12'))
    z=[float(q['lat_us']) for q in t if q['status']=='entered']
    print('transition',s,len(t),Counter(q['status'] for q in t),median(z) if z else '-',max(z,default='-'))
print('matching Zero20',Counter(x['same_executed_widths'] for x in read('reviewE/formal-crosscheck-01/zero20_prefix.csv')))
print('Multi12',len(M),'near40',[(x['input'],x['low_slices']) for x in M.values() if int(x['low_slices'])>=38])
for field in ['min_ipc','worst_100us']:
    v=min(M.values(),key=lambda x:float(x[field]));print(field,v['input'],v[field])
print('max low streak',max(int(x['longest_low_slices']) for x in M.values()))
print('old matches',sumint(list(read('reviewE/formal-crosscheck-01/zero20_prefix.csv')),'fields_checked'))
print('fields',sumint(list(read('reviewE/formal-crosscheck-01/checks.csv')),'fields_windows'))
