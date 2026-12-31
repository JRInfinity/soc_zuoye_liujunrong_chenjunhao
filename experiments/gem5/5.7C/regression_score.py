from base_scores import *
from archive_io import digest
old={r['case']:r for r in csv_rows(PRIOR/'tables/summary.csv')}
flags={r['case']:r['low_mask'] for r in csv_rows(PRIOR/'tables/low_masks.csv')}
cases={c.name:c for c in regressions()}
data=[]
for c in cases.values():
    a,b=score(c,cases[c.base_case])
    ref=old[c.name]
    ks=['cpu%d_%s'%(i,x) for i in range(4) for x in ('inst','cycles','ratio')]+['low_slices','low_core_slices','longest_low_slices','gate_idle','slots','grants','npu0_tiles','npu1_tiles','npu0_requests','npu1_requests','max_gap0_us','max_gap1_us','isp_loss','display_loss','isp_due','display_due','pass40']
    diff={k:(str(a[k]),ref[k]) for k in ks if str(a[k])!=ref[k]}
    assert not diff,(c.name,diff)
    assert b['low_mask']==flags[c.name]
    p=load(output(c)/'regression.json')
    for file in ['mapping.json','cpu0_phase.tsv','switches.tsv','edges.jsonl','switch_control.jsonl']:
        from native_support import open_raw
        path=official(c)
        if not list(path.glob(file+'*')) and not list(historical(c).glob(file+'*')):continue
        with open_raw(path,file,'rb') as cur,open_raw(historical(c),file,'rb') as src:
            assert cur.read()==src.read(),(c.name,file)
    data.append(dict(case=c.name,attempt=official(c).name,windows=p['native_segments'],native_fields=p['native_fields'],snapshots=p['snapshots'],same_mask=1,low=a['low_slices'],npu0=a['npu0_tiles'],npu1=a['npu1_tiles'],diffs=0))
table(Path('tables/regression.csv'),data)
print('REGRESSION PASS',len(data))
