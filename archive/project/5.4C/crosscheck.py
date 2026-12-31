"""Compare independent source reconstruction with primary results, without rounding thresholds."""
from native_support import csv_rows as read,table
from plan import BATCH
from fractions import Fraction as Q
from collections import defaultdict
import json,math,sys
def check(folder):
    modes={r['case']:r for r in read(BATCH/'review/independent.csv')}
    masks={r['case']:r['low_mask'] for r in read(folder/'low_masks.csv')}
    out=[]
    for r in read(folder/'summary.csv'):
        c=r['case'];ref=modes[c];fields=0
        def match(key,a,b):
            nonlocal fields
            fields+=1
            if a==b:return
            if a in ('NA','') and b in ('NA',''):return
            assert a not in ('NA','') and b not in ('NA','') and Q(a)==Q(b),(c,key,a,b)
        for k in 'case mode base_case b0 b1 attempt gate_windows changes highs pulses rejected slots grants natural_idle gate_idle blocked0 blocked1 tiles npu0_tiles npu1_tiles isp_loss display_loss isp_due display_due isp_delivered display_delivered low_slices low_core_slices longest_low_slices cpu_pass media_pass pass20 pass40 pass80 pass_unlimited'.split():
            match(k,r[k],ref[k])
        match('low map',masks[c],ref['low_mask'])
        for h in ['min_ipc','worst_100us']+[f'cpu{i}_ratio' for i in range(4)]:
            assert abs(float(r[h])-float(Q(ref[h])))<1e-14,(h,c)
            fields+=1
        for i in range(4):
            for t in ['inst','cycles']:
                match(t,r[f'cpu{i}_{t}'],ref[f'cpu{i}_{t}'])
                match(t,r[f'base_cpu{i}_{t}'],ref[f'cpu{i}_base_{t}'])
        for i in range(2):
            match('credit',r[f'npu{i}_unfinished_delta'],ref[f'npu{i}_credit_delta'])
            match('max gap',Q(r[f'max_gap{i}_us'] or '0')*1000000,int(ref[f'npu{i}_gap_ps']))
        for name in ('isp','display','npu0','npu1','npu'):
            match(name,r[name+'_requests'],ref[name+'_grants'])
        for k,t in [('p_missing','stale_p'),('s_missing','missing_s'),('block_reject','rejected_block'),('spacing_reject','rejected_spacing'),('budget_reject','rejected_cap'),('windows_blocked','first_block_windows'),('slot_phase_shifts','period_actions')]:
            match(k,r[k],ref[t])
        folder0=BATCH/'analysis'/c/r['attempt']
        reviewdir=max(x.parent for x in (BATCH/'review/cases'/c/r['attempt']).glob('check-*/receipt.json'))
        dec=read(folder0/'execution.csv')
        for a,b in zip(dec[5:],read(reviewdir/'decisions.csv'),strict=True):
            for k in ['period','prev_period','p_valid','s_valid','high','reason','pulse','leader','P','S']+['S'+str(i) for i in range(4)]+['R'+str(i)+str(j) for i in range(4) for j in range(2)]:
                match(k,a[k],b[k])
            match('gate',a['gate'],b['on'])
            match('j',a['slice'],b['j'])
        for a,b in zip(read(folder0/'segments_100us.csv'),read(reviewdir/'segments.csv'),strict=True):
            for key in a.keys() & b.keys():match(key,a[key],b[key])
            for i in range(2):match('blocks',a[f'npu{i}.completedTiles'],b[f'npu{i}_tiles'])
        out.append(dict(case=c,attempt=r['attempt'],check=reviewdir.name,windows=400,decisions=395,tests=fields,differences=0))
    table(folder/'crosscheck.csv',out)
    print('CROSSCHECK',len(out),'roles',sum(e['tests'] for e in out),'fields, 0 differences')
if __name__=='__main__':check(BATCH if len(sys.argv)==1 else BATCH/'progress-tables'/sys.argv[1])
