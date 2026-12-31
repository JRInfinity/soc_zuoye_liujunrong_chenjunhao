"""Strict equivalence to selected physical runs, with actual paired scoring."""
from base_scores import *
from archive_io import digest
import time
refs={r['case']:r for r in csv_rows(DROOT/'tables/summary.csv')}
masks={r['case']:r['low_mask'] for r in csv_rows(DROOT/'tables/low_masks.csv')}
report=[]
for c in regressions():
    x=output(c)
    reg=load(x/'regression.json')
    new=official(c);old=historical(c)
    files={name:{q['raw_file']:q['raw_sha256'] for q in load(p/'receipt.json')['raw']} for name,p in [('old',old),('new',new)]}
    required=['probe.jsonl','mapping.json','switches.tsv','bank_decisions.jsonl','edges.jsonl','switch_control.jsonl','openings.jsonl','first_block.jsonl','cpu0_service.bin']
    required+= [z for z in ['cpu0_phase.tsv','first_release.jsonl','activity_edges.jsonl'] if z in files['old']]
    for f in required:
        assert files['old'][f]==files['new'][f],(c.name,f)
    a,fl=score(c,base(c));ref=refs[c.name]
    fields=set(a)&set(ref)-{'kind','run','base_run','block_us'}
    if c.role in DROLES: assert ref['block_us']=='vary' and int(a['block_us'])==4
    assert fl['low_mask']==masks[c.name]
    for k in fields:
        assert str(a[k])==ref[k],(c.name,k,a[k],ref[k])
    for t in ['segments_100us.csv','execution.csv','credits.csv']:
        assert digest(x/t)==digest(reference(c)/'analysis'/c.name/'attempt-01'/t),(c.name,t)
    report.append(dict(case=c.name,attempt=new.name,snapshots=reg['snapshots'],windows=reg['native_segments'],native=reg['native_fields'],score_fields=len(fields),equal_files=len(required)+3,diff=0,low=a['low_slices'],tiles=a['tiles'],pass40=a['pass40']))
table(Path('tables/regression.csv'),report)
assert len(report)==8
print('PASS',len(report),'\n',report)
with open('regress.pass','x') as f:print(digest(Path('tables/regression.csv'))[1],' tables/regression.csv',file=f)
