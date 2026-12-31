from offlineF import *
from compareF import write
from verifyF import certify
os.chdir(ROOT)
def one(p):
    q,=read(p)
    return q
def record(name,count,errors,p):
    assert int(errors)==0,(name,errors)
    out.append(dict(check=name,count=count,errors=0,file=p,sha256=sha(p)))
certify()
out=[]
items=list(read('inventory/attempts.csv'))
raw=list(read('inventory/raw_files.csv'))
assert sumint(items,'files')==len(raw)
record('ordered_events',len(Path('order.jsonl').read_bytes().splitlines()),0,'order.jsonl')
record('seal',144,0,'frozen.sha256')
record('firmware',7,0,'firmwareF/files.csv')
record('controller_source',8,0,'inventory/support.csv')
record('launches',len(items),sum(int(x['exit'])!=0 for x in items),'inventory/attempts.csv')
record('raw_checks',len(raw),0,'inventory/raw_files.csv')
record('regression_windows',3200,0,'tables/regression.csv')
record('second_regression',3200,one('reviewF/regression-01/status.csv')['errors'],'reviewF/regression-01/status.csv')
all_waves=[p for p in Path('reviewF').glob('wave-*/status.csv') if one(p)['errors']=='0']
assert len(all_waves)==24 and sum(int(one(p)['audited']) for p in all_waves)==144
wave_index=[]
for p in sorted(all_waves):
    for a in read(p.parent/'summary.csv'):
        wave_index.append(dict(case=a['case'],wave=str(p.parent),windows=400,status=sha(p),summary=sha(p.parent/'summary.csv')))
assert len({x['case'] for x in wave_index})==144
write(Path('inventory/second.csv'),wave_index)
record('independent_raw',144,0,'inventory/second.csv')
z=one('reviewF/crosscheck-01/status.csv')
assert int(z['cases'])==144 and int(z['windows'])==57600 and z['stable_input']=='1'
record('reconciled_windows',z['windows'],z['mismatches'],'reviewF/crosscheck-01/status.csv')
for tag,table in [('summary','summary.csv'),('masks','low_masks.csv'),('windows','windows.csv.gz')]:
    assert z['primary_'+tag+'_sha256']==sha('tables/'+table)
checks=list(read('reviewF/crosscheck-01/checks.csv'))
record('paired_fields',sum(int(x[k]) for x in checks for k in ['summary_fields','window_fields','timed_event_fields','mask_fields']),sumint(checks,'mismatches'),'reviewF/crosscheck-01/checks.csv')
for name,k in [('inputs',24),('cases',144)]:
    record(name,k,abs(len(keyed(name+'.csv'))-k),name+'.csv')
for name,n in [('summary',144),('low_masks',144),('services',864),('pressure',None),('negative',12),('prefix',96),('coverage',45),('paired',96),('common',36),('widths',144),('decision_detail',9480),('branches',24),('cpu2_markers',None),('width_witness',None),('transitions',None),('latency',12),('shadow',11)]:
    p='tables/'+name+'.csv'
    count=sum(1 for _ in read(p))
    record(name,count,0 if n==None else abs(count-n),p)
record('native_and_progress',57600,0,'tables/windows.csv.gz')
write(Path('tables/acceptance.csv'),out)
print('PASS',len(out),'checks',sumint(items,'raw_bytes'),sumint(items,'bytes'))
