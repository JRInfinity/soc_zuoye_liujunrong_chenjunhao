"""Pre-intervention validation; this tool has no role in the ranking of candidate times."""
from base_scores import *
from signals import rows
import hashlib
from archive_io import now
def validate():
    profile=rows('white.csv')
    up=BATCH/'upstream'
    refs={c.ref for c in bases()}
    prior={t['case']:t for t in rows(OLD/'summary.csv') if t['case'] in refs}
    masks={r['case']:r['low_mask'] for r in rows(OLD/'low_masks.csv') if r['case'] in refs}
    old={}
    with (SA/'tables/windows.csv').open() as f:
        for r in csv.DictReader(f):
            if r['case'] in refs:old.setdefault(r['case'],[]).append(r)
    table(up/'prior_53a.csv',[r for ls in old.values() for r in ls])
    table(up/'prior_52.csv',prior.values())
    table(up/'prior_masks.csv',[dict(case=k,low_mask=v) for k,v in masks.items()])
    report=[]
    for c in bases():
        a,m=score(c,Case(c.input,'cpu-only'))
        before=prior[c.ref]
        assert masks[c.ref]==m['low_mask'] and len(m['low_mask'])==400
        for k in ('slots','grants','tiles','npu0_tiles','npu1_tiles','npu0_requests','npu1_requests','isp_requests','display_requests','isp_loss','display_loss','low_slices','low_core_slices','cpu0_inst','cpu1_inst','cpu2_inst','cpu3_inst'):
            assert int(before[k])==a[k],(c.name,k)
        assert load(output(c)/'regression.json')['differences']==0
        assert rows(output(c)/'segments_100us.csv')==rows(OLD/'analysis'/c.ref/'attempt-01/segments_100us.csv')
        h=Case(c.input,'hold')
        calib=[v for v in profile if v['input']==c.input]
        assert len(calib)==len(old[h.ref])==400
        u=c.mode=='cpu-only'
        for row,orig,seg in zip(calib,old[h.ref],read(c),strict=True):
            assert int(orig['idx'])==seg['slice']==int(row['k'])
            for i in range(4):
                pref=('u_' if u else '')+f'cpu{i}_'
                for name,src in [('inst','inst'),('cycles','cycles'),('targets','targets'),('wait','target_ticks')]:
                    assert int(orig[pref+name])==seg[f'cpu{i}_'+src]
            if u:continue
            for new,oldcol in [('num','score_num'),('den','score_den'),('valid','valid_mask'),('leader','leader'),('streak','low_streak')]:
                assert row[new]==orig[oldcol],(c.name,new,seg['slice'],row[new],orig[oldcol])
        lo=sum(r['qual']=='low' for r in calib[:-1])
        hi=sum(r['qual']=='high' for r in calib[:-1])
        if not u:
            idx=list(PERIOD).index(c.input)
            assert (a['low_slices'],lo,hi)==([22,43,24,51][idx],[37,114,50,51][idx],[117,173,123,158][idx])
        report.append(dict(case=c.name,reference=c.ref,windows=400,snapshots=401,low=a['low_slices'],low_S2=lo if not u else '',high_S=hi if not u else '',
              empty=sum(r['level']=='X' for r in calib[:-1]) if not u else '',eligible=399 if not u else '',native_diff=0,signal_diff=0 if not u else '',mask_diff=0,markers_diff=0))
    table(BATCH/'regression.csv',report)
    print(now(),'Eight fresh baseline regressions PASS')
if __name__=='__main__':validate()
