from pathlib import Path
from native_support import csv_rows,table
from archive_io import digest,now
from transfer56 import save
from collections import Counter
from datetime import datetime
from statistics import median
import json,csv,gzip,os
from fractions import Fraction
d=Path(__file__).resolve().parent
def acceptance():
    main=csv_rows(d/'summary.csv');lead=csv_rows(d/'launches.csv');files=csv_rows(d/'raw_files.csv')
    m=csv_rows(d/'manifest.csv')
    assert [r['case'] for r in m]==[r['case'] for r in main]
    stamps=csv_rows(d/'raw_proof.csv')
    pref=csv_rows(d/'review/output/prefix.csv')
    a=csv_rows(d/'crosscheck.csv')
    assert len(a)==len(main)==len(stamps)==244
    assert len(files)==sum(int(r['n']) for r in lead)
    loc={r['case']:r for r in lead if r['selected']=='1'}
    sub=csv_rows(d/'review/output/summary.csv')
    assert set(r['case'] for r in sub)==set(r['case'] for r in m)
    assert not csv_rows(d/'review/output/failure-ABCD.csv') and not csv_rows(d/'review/output/pending-ABCD.csv')
    anchor={}
    for s in sub:
        key=s['case']
        assert all(s[k]==loc[key][k] for k in ('attempt','stats_sha256','command_sha256'))
        assert s['firmware_files_verified']=='3' and s['binary_verified']=='1'
        assert s['binary_sha256']=='fb9e8e1f8f3cf9045321b540d05068936600bf12f7c8da4fc6afab0fb3623bfc'
        anchor[key]=s
    for row in main:
        key=row['case'];r=anchor[key]
        for k in ['low_slices','low_core_slices','npu0_tiles','npu1_tiles','isp_loss','display_loss','gate_windows','pulses','slots','grants']:
            assert r[k]==row[k],(key,k)
    sm=[];proof=[];neg=[]
    for g in ('A','B','C','D','X','probe'):
        launched=[r for r in lead if r['group']==g]
        sel=sorted([r for r in launched if r['selected']=='1'],key=lambda x:x['case'])
        items=[r for r in main if r['group']==g];aud=[r for r in a if r['case'] in {u['case'] for u in items}]
        pa=[p for p in pref if p['group']==g]
        assert all(int(p['matches']) and int(p['queued_and_native_snapshot_mismatches'])==0 for p in pa)
        eq=[x for x in pa if x['same_warmup']=='1']
        diff=[x for x in pa if x['same_warmup']=='0']
        assert all(p['raw_startup_different']=='1' and p['matching_action_prefix_windows']=='0' and (p['case'].endswith('-F42') or p['compared_to'].endswith('-F42')) for p in diff)
        if g in ('C','D'):
            neg+=csv_rows(d/'stages'/g/'negative.csv')
        raw=[f for f in files if f['path'].split('/')[1] in {s['case'] for s in launched}]
        assert len(raw)==sum(int(x['n']) for x in launched)
        assert len(sel)=={'A':24,'B':8,'C':100,'D':112,'X':2,'probe':6}[g]
        u=sum(x['role']=='U' for x in items)
        sm.append(dict(group=g,launched=len(launched),selected=len(sel),nonzero_exit=sum(x['exit']!='0' for x in launched),main=len(items),U=u,mixed=len(items)-u,old_refs=8 if g=='B' else 0,passed40=sum(int(x['pass40'] or 0) for x in items),
             dual_windows=sum(int(q['windows']) for q in aud),decisions=sum(int(q['decisions']) for q in aud),compare_fields=sum(int(q['checks']) for q in aud),errors=sum(int(q['errors']) for q in aud),
             eligible_prefixes=len(eq),different_warmup=len(diff),same_actions=sum(int(x['all_controls_same']) for x in eq),prefix_windows=sum(int(x['matching_action_prefix_windows']) for x in eq),files=len(raw),gzip=sum(x['codec']=='gzip' for x in raw),bytes=sum(int(x['bytes']) for x in raw),original_bytes=sum(int(x['original_bytes']) for x in raw),stats_bytes=sum(int(x['stats_bytes']) for x in sel)))
        import hashlib
        payload=''.join('\t'.join([g]+[x[k] for k in ('case','attempt','stats_bytes','stats_sha256','command_sha256')])+'\n' for x in sel)
        proof.append(dict(group=g,n=len(sel),started=min(x['started'] for x in sel),ended=max(x['ended'] for x in sel),selected_sha256=hashlib.sha256(payload.encode()).hexdigest()))
    assert len(neg)==36 and all(x['mismatch']=='0' for x in neg)
    table(d/'acceptance.csv',sm);table(d/'negative.csv',neg);table(d/'anchors.csv',proof)
    save('acceptance',sm);save('launch_proof',proof)
    print(now(),'formal',len(main),'auxiliary',len(lead)-244,'packed',sum(int(x['bytes']) for x in files),'uncompressed',sum(int(x['original_bytes']) for x in files))
if __name__=='__main__':acceptance()
