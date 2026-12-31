"""Second implementation. Pass a paired raw run to independent review/verify.py."""
import json,sys,subprocess,traceback,os
from concurrent.futures import ProcessPoolExecutor
from plan import *
from run import official
from archive_io import write_json,now
from native_support import table,csv_rows
from review.verify import audit
from audit import output,load

def check(it):
    c,base=it
    d=output(c)
    final=d/'independent.json'
    if final.is_file():return True
    try:
        reference=historical(c) if c.name in ['e75HDn-fixed40','e75O-fixed28'] else None
        result=audit(official(c),official(base),reference)
        write_json(final,result)
        print(now(),c.name,'independent raw/paired PASS',flush=True)
        return True
    except Exception:
        traceback.print_exc()
        print(now(),c.name,'FAIL',flush=True)
        return False
def reconcile():
    masks={r['case']:r['low_mask'] for r in csv_rows(BATCH/'low_masks.csv')}
    rows=[]
    for s in csv_rows(BATCH/'summary.csv'):
        c=lookup[s['case']]
        b=load(output(c)/'independent.json')
        assert b['low_mask']==masks[c.name]
        for k,kb in [('low_slices','low_slices'),('longest_low_slices','longest_low'),('isp_loss','isp_loss'),
                     ('display_loss','display_loss'),('cpu_pass','cpu_pass'),('isp_due','isp_due'),('display_due','display_due')]:
            assert int(s[k])==b[kb]
        if c.mode!='cpu-only':assert int(s['pass40'])==b['joint_pass']
        for j,v in enumerate(b['ipc']):
            for k in ('inst','cycles'):assert int(s[f'cpu{j}_{k}'])==v[k] and int(s[f'base_cpu{j}_{k}'])==v['base_'+k]
        for j,v in enumerate(b['devices']):
            assert int(s[f'npu{j}_tiles'])==v['tiles'] and int(s[f'npu{j}_requests'])==v['new']
        rows.append(dict(case=c.name,base=c.base_case,checked=b['segments'],fine_intervals=b['fine_intervals'],
                 cpu_video_low_mask_match=1,hardware=1,request_conservation=1,dram_native=1,native_sha_checked=1))
    table(BATCH/'crosscheck.csv',rows)

if __name__=='__main__':
    lookup={c.name:c for c in all_cases() if c.kind!='smoke'}
    if '--compare' in sys.argv:reconcile()
    else:
        todo=[(c,lookup[c.base_case]) for c in lookup.values() if official(c) and official(c.base_case)
              and (output(c)/'audit.json').exists() and (len(sys.argv)==1 or c.name in sys.argv)]
        with ProcessPoolExecutor(max_workers=4) as p:
            result=list(p.map(check,todo))
        assert result and all(result)
