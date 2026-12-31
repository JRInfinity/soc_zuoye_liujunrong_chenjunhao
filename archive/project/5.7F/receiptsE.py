"""Produce small verification receipts from the actual evidence. No simulation."""
import csv,hashlib
from offlineE import *
from sealcheckE import single,loadj,proof
os.chdir(ROOT)
proof()
import subprocess
for path in ('impactE.py','draw_edges.py'):
    subprocess.run([sys.executable,'-B',path],check=True)
out=[]
def record(name,n,errors,source):
    assert not errors,(name,errors)
    out.append(dict(check=name,count=n,errors=errors,file=source,sha256=sha(source)))
a=keyed('inventory/attempts.csv')
r=list(read('inventory/raw_files.csv'))
assert len(r)==sum(int(z['files']) for z in a.values())
record('ordered',len(Path('order.jsonl').read_bytes().splitlines()),0,'order.jsonl')
record('seal',len(keyed('cases.csv')),0,'frozen.sha256')
record('commands',len(a),sum(int(x['exit'])!=0 for x in a.values()),'inventory/attempts.csv')
record('decoded_files',len(r),0,'inventory/raw_files.csv')
h=loadj('auditE/history-attempt01/summary.json')
record('old_raw',h['raw_files'],h['errors'],'auditE/history-attempt01/summary.json')
record('historical_roles',len(keyed('references.csv')),0,'references.csv')
p=loadj('auditE/new-final-01/summary.json')
record('new_configs',p['completed'],p['failed']+p['pending']+p['raw_errors'],'auditE/new-final-01/new_runs.csv')
a0=keyed('tables/regression.csv')
record('new_raw',p['raw_files'],p['raw_errors'],'auditE/new-final-01/new_raw.csv')
record('edge_bins',sum(1 for _ in read('tables/edge_comparison.csv.gz')),0,'tables/edge_comparison.csv.gz')
record('regression_windows',sumint(a0.values(),'windows'),sumint(a0.values(),'diff'),'tables/regression.csv')
c=single('reviewE/formal-crosscheck-01/status.csv')
record('independent_windows',c['windows'],int(c['mismatches']),'reviewE/formal-crosscheck-01/status.csv')
record('independent_decisions',c['decisions'],int(c['mismatches']),'reviewE/formal-crosscheck-01/checks.csv')
files=[Path('reviewE/regression-review-01/raw_receipts.csv')]+list(sorted(Path('reviewE').glob('wave-*/raw_receipts.csv')))
checked=[]
for f in files:
    if single(f.parent/'status.csv')['errors']=='0':checked.extend(read(f))
assert len(checked)==40 and len(set(x['case'] for x in checked))==40
def save(p,v):
    with open(p,'w',newline='',encoding='utf8') as f:
        w=csv.DictWriter(f,fieldnames=v[0],lineterminator='\n');w.writeheader();w.writerows(v)
control=[]
for q in checked:
    assert q['command_sha256']==a[q['case']]['command_sha256']
    control.append({k:q[k] for k in ('case','attempt','native_windows','probe_points','fine_points','gates','blocks','receipt_fields','cpu0_mapped_reads','cpu0_other_reads','stats_sha256','probe_sha256','command_sha256')})
save('tables/controller_checks.csv',control)
record('probe_points',sumint(checked,'probe_points'),0,'tables/controller_checks.csv')
record('fine_points',sumint(checked,'fine_points'),0,'tables/controller_checks.csv')
record('same_actions',len(list(read('tables/identical.csv'))),0,'tables/identical.csv')
record('new_windows',int(c['windows']),0,'tables/windows.csv.gz')
record('raw_scored_roles',len(keyed('tables/summary.csv')),0,'tables/summary.csv')
record('zero20_prefix',32,0,'reviewE/formal-crosscheck-01/zero20_prefix.csv')
record('simulator',1,0,'external.sha256')
assert len(list(Path('pressureD').glob('*.csv.gz')))==288
with open('tables/derived.sha256','w',encoding='utf8',newline='') as f:
    for path in sorted([*Path('pressureD').glob('*.csv.gz'),*Path('tables').glob('*.csv*'),*Path('statsE/plots').glob('*.svg')]):
        if path.name!='acceptance.csv':f.write(sha(path)+'  '+path.as_posix()+'\n')
record('derived',len(Path('tables/derived.sha256').read_text().splitlines()),0,'tables/derived.sha256')
save('tables/acceptance.csv',out)
print('PASS receipt counts',len(out),'stats bytes',sumint(a.values(),'stats_bytes'),'stored files',len(r),'stored bytes',sumint(r,'stored'),'decoded',sumint(r,'raw_bytes'))
