"""Compare two independently authored readers of the original run directories."""
from pathlib import Path
import json,csv,sys
from fractions import Fraction
from native_support import csv_rows,table
from plan import *
from archive_io import now
def main():
    folder=BATCH/('interim/'+sys.argv[1] if len(sys.argv)>1 else '')
    left=csv_rows(folder/'summary.csv')
    masks={r['case']:r['low_mask'] for r in csv_rows(folder/'low_masks.csv')}
    right={x['case']:x for x in csv_rows(BATCH/'review/summary.csv')}
    timeline=csv_rows(folder/'transitions.csv')
    out=[]
    for a in left:
        c=a['case'];b=right[c];root=BATCH/'review/cases'/c/b['attempt']
        r=sorted(root.glob('check-*/receipt.json'))[-1].parent
        seg=BATCH/'analysis'/c/b['attempt']
        d0=csv_rows(seg/'execution.csv')[5:];d1=csv_rows(r/'decisions.csv')
        assert len(d0)==len(d1)==395
        hits=0
        for x,y in zip(d0,d1):
            for key in ['P','S','p_valid','s_valid','high','pulse','period','reason','leader','j','on']:
                val=x[dict(on='gate',j='slice').get(key,key)]
                other='' if y[key]=='NA' else y[key]
                if key in ('P','S') and other:other=str(Fraction(other))
                assert val==other,(c,x['slice'],key,val,other)
                hits+=1
        n=0
        for k in ['case','tiles','gate_windows','pulses','rejected','highs','blocked0','blocked1','slots','grants','isp_loss','display_loss',
          'display_delivered','isp_delivered','display_due','isp_due','natural_idle','npu0_tiles','npu1_tiles','pass40','pass20','pass80','pass_unlimited']+[
          'cpu%d_%s'%(i,key) for i in range(4) for key in ('inst','cycles')]+([] if a['role']=='U' else ['low_slices','low_core_slices','longest_low_slices','cpu_pass','media_pass']):
            assert a[k]==b[k],(c,k,a[k],b[k])
            n+=1
        if a['role']!='U':
            assert masks[c]==b['low_mask']
            for i in range(4):assert abs(float(a[f'cpu{i}_ratio'])-float(b[f'cpu{i}_ratio']))<1e-14
            for i in range(2):assert Fraction(a[f'max_gap{i}_us'])*US==int(b[f'npu{i}_max_gap_ps'])
        assert int(a['changes'])==int(b['changes'])+(a['role']=='RR40')
        for k in ['isp','display','npu0','npu1']:assert a[k+'_requests']==b[k+'_grants']
        trans=[x for x in timeline if x['case']==c]
        for x,y in zip(trans,csv_rows(r/'transitions.csv'),strict=True):
            for key in ['t0','t1','t2','t3']:
                s=x[key+'_us']
                assert (int(Fraction(s)*US+EPOCH) if s else '')==(int(y[key]) if y[key] else ''),(c,key,s,y[key])
            if a['role']!='U':
                assert (x['phase_low'],x['first10_low'])==(y['phase_low'],y['first10_low']),(c,x['event'])
        out.append(dict(case=c,review=r.relative_to(BATCH),summary_fields=n,segments=400,decisions=395,decision_fields=hits,events=len(trans),differences=0))
    table(folder/'crosscheck.csv',out)
    print(now(),'compared',len(out),'roles',len(out)*395,'decisions',len(out)*2,'transitions; zero mismatch')
if __name__=='__main__':main()
