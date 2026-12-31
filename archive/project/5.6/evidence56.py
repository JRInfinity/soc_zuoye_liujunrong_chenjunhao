"""Thin transport proof from two independent readers. No gem5 execution."""
from native_support import csv_rows,table
from pathlib import Path
from collections import Counter
import sys,csv,gzip,json,hashlib
from archive_io import digest,now
root=Path(__file__).resolve().parent
def make(g):
    folder=root/'stages'/g;fig=[]
    header=None
    from collections import defaultdict
    timeline=defaultdict(list)
    with gzip.open(folder/'timeline.csv.gz','rt') as f0:
        for line in csv.DictReader(f0):timeline[line['case']].append(line)
    lows={x['case']:x for x in csv_rows(folder/'low_masks.csv')}
    counts={x['case']:x for x in csv_rows(folder/'crosscheck.csv')}
    with gzip.open(folder/'transport.csv.gz','wt',encoding='utf-8',newline='',compresslevel=4) as f:
        for u in csv_rows(folder/'summary.csv'):
            case=u['case'];a=Path(u['run']).name
            primary=root/'analysis'/case/a
            sec=root/'review'/'output'/case/a
            sec=(root/'review'/json.loads((sec/'audit.json').read_text())['window_table']).parent
            from assemble import cross
            from analysis_plan import mains
            c=next(c for c in mains() if c.name==case)
            assert str(cross(c,u,lows[case],timeline[case])['checks'])==counts[case]['checks']
            credit=csv_rows(primary/'credits.csv')
            timing=csv_rows(primary/'execution.csv')
            raw=csv_rows(sec/'windows.csv')
            assert len(raw)==len(timing)==400 and len(credit)==800
            for j,(v,m) in enumerate(zip(raw,timing)):
                assert int(v['slice'])==j+1==int(m['slice'])
                for k in ('decision_tick','kept_slot','next_slot'):v[k]=m[k]
                for i in (0,1):
                    z=credit[j*2+i]
                    assert int(z['npu'])==i and int(z['slice'])==j+1
                    for k in ('weight','partial_x','fetch_ahead','issued_y','retained','inflight'):
                        v['npu'+str(i)+'_'+k]=z[k]
                    assert v[f'npu{i}_unfinished_credit_delta']==z['uncompleted_credit_delta']
                if not header:
                    header=list(v);out=csv.DictWriter(f,header,lineterminator='\n');out.writeheader()
                out.writerow(v)
            sr=csv_rows(sec/'summary.csv')[0]
            assert sr['case']==case and int(sr['checked_requests'])==1
            fig.append({k:sr[k] for k in ('case','group','attempt','role','hz','epoch_ms','native_windows','checked_cfg','checked_controller','checked_requests','firmware_files_verified','binary_verified','mapping_sha256','startup_sha256','stats_sha256','command_sha256','slots_at_boundary','npu0_max_gap_ps','npu1_max_gap_ps','cpu0_mapped0','cpu0_mapped1','cpu0_unmapped','earlier_chain_selections')})
    table(folder/'raw_proof.csv',fig)
    print(now(),g,'primary credits and secondary counters',len(fig),digest(folder/'transport.csv.gz'))
def combine(names):
    for n in names:
        p=root/(n+'.csv.gz')
        with gzip.open(p,'wt',newline='',compresslevel=5) as f:
            for g in 'ABCD':
                with gzip.open(root/'stages'/g/p.name,'rt',newline='') as src:
                    header=src.readline()
                    if g=='A':
                        ref=header;f.write(header)
                    assert ref==header,(g,n)
                    count=0
                    for line in src:f.write(line);count+=1
                    expected=dict(A=24,B=8+(8 if n=='timeline' else 0),C=100,D=112)[g]
                    assert count==400*expected
        print(now(),p.name,digest(p))
def join():
    for key in ('summary','low_masks','coverage','common','pairs','time_checks','changes','transitions','regions','startup','crosscheck','raw_proof'):
        rows=[r for g in 'ABCD' for p in [root/f'stages/{g}/{key}.csv'] if p.exists() for r in csv_rows(p)]
        table(root/(key+'.csv'),rows)
    table(root/'b_compare.csv',csv_rows(root/'stages/B/b_compare.csv'))
    table(root/'references.csv',[dict(case='B-'+r['layout']+'-'+r['role'],original_case=r['layout']+'-'+r['role'],**r) for r in csv_rows(root/'b_references.csv')])
    assert len(csv_rows(root/'summary.csv'))==244
    combine(['timeline','transport'])
def add_ref():
    rows=[]
    for f in csv_rows(root/'b_references.csv'):
        path=Path(f['path']);alias='B-'+path.parent.name
        r=json.loads((path/'receipt.json').read_text())
        assert r['exit']==0
        for p in path.iterdir():
            if not p.is_file():continue
            sz,h=digest(p)
            rows.append(dict(case=alias,old=path.parent.name,path=p.as_posix(),bytes=sz,sha256=h))
    assert len(rows)==184
    table(root/'references_raw.csv',rows)
if __name__=='__main__':
    for z in sys.argv[1:]:
        if z=='refs':add_ref()
        elif z=='join':join()
        else:
            for tag in z:make(tag)
