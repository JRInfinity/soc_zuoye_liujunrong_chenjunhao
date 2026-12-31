"""Create concise receipt tables without reformatting measurements for threshold checks."""
from ledger import *
from verify import csvhash
from charts import read
import shutil
def receipts():
    cases=all_cases()
    table(BATCH/'functional.csv',[x for c in probes() for x in read(official(c)/'functional.csv')])
    table(BATCH/'trace_checks.csv',[dict(case=c.name,**{k:v for k,v in load(output(c)/'trace.json').items() if k in ('requests','tiles','released_tiles','errors')},
        rejections=load(output(c)/'audit.json')['trace_rejections']) for c in cases if c.mode!='cpu-only'])
    clocks=[]
    for c in cases:
        run=official(c)
        with (run/'switches.tsv').open() as f:marks=list(csv.DictReader(f,delimiter='\t'))
        for cpu in (1,3):
            sub=[t for t in marks if int(t['cpu'])==cpu]
            a=[int(t['error_ps']) for t in sub]
            clocks.append(dict(case=c.name,cpu=cpu,count=len(sub),start_target_ps=sub[0]['target_tick'],start_actual_ps=sub[0]['actual_tick'],
             first_stream_target_ps=sub[1]['target_tick'] if len(sub)>1 else '',first_stream_actual_ps=sub[1]['actual_tick'] if len(sub)>1 else '',
             last_target_ps=sub[-1]['target_tick'],last_actual_ps=sub[-1]['actual_tick'],min_error_ps=min(a),max_error_ps=max(a),
             mean_error_ps=sum(a)/len(a),sha256=digest(run/'switches.tsv')[1]))
    table(BATCH/'clock_checks.csv',clocks)
    main=[c for c in cases if c.mode=='cpu-only']
    rows=[]
    for i,c in enumerate(main):
        for b in main[:i]:
            if (c.addr[:1],c.phase,c.layout)!=(b.addr[:1],b.phase,b.layout):continue
            a,d=(read(output(v)/'segments_100us.csv') for v in (c,b))
            keys=[k for k in a[0] if k.startswith('cpu')]
            mism=sum(x[k]!=y[k] for x,y in zip(a,d,strict=True) for k in keys)
            rows.append(dict(first=c.name,second=b.name,checked_cpu_columns=len(keys),segments=len(a),mismatches=mism))
            assert not mism
    table(BATCH/'negative.csv',rows)
    full=read('summary.csv')
    select=[s for s in full if s['kind']=='main' and s['mode']!='cpu-only']
    sensitivity=[]
    for key in ('pass20','pass40','pass80','pass_unlimited'):
        sensitivity.append(dict(gate=key,accepted=sum(int(r[key]) for r in select),mixed=len(select),
                   inputs_covered=len({r['input'] for r in select if int(r[key])}),inputs=6))
    table(BATCH/'sensitivity.csv',sensitivity)
    matched=[]
    for hi in full:
        if hi['hz']!='90' or hi['mode']=='cpu-only':continue
        lo=next(t for t in full if t['case']==hi['case'].replace('e90','e75',1))
        assert lo['pass40']=='1'
        assert lo['slots']==hi['slots']
        assert lo['base_case']!=hi['base_case']
        p=dict(input75=lo['input'],input90=hi['input'],mode=hi['mode'],slots_each=hi['slots'])
        for t in (lo,hi):
            for k in ('case','base_case','isp_due','display_due','isp_loss','display_loss','min_ipc','low_slices','npu0_tiles','npu1_tiles','tiles','pass40'):
                p[k+'_'+t['hz']]=t[k]
            for group,devices in [('NPU',('npu0','npu1')),('media',('isp','display'))]:
                p[group+'_requests_'+t['hz']]=sum(int(t[z+'_requests']) for z in devices)
        p['extra_media_grants']=p['media_requests_90']-p['media_requests_75']
        p['delta_NPU_grants']=p['NPU_requests_90']-p['NPU_requests_75']
        matched.append(p)
    assert len(matched)==6
    table(BATCH/'video_pairs.csv',matched)
    diffrows=[]
    for inp in sorted(set(r['input'] for r in select)):
        passed=[s for s in select if s['input']==inp and s['pass40']=='1']
        for i,a in enumerate(passed):
            for b in passed[i+1:]:
                diffrows.append(dict(input=inp,a=a['mode'],b=b['mode'],tiles_a=a['tiles'],tiles_b=b['tiles'],
                    difference_a_minus_b=int(a['tiles'])-int(b['tiles']),npu0_delta=int(a['npu0_tiles'])-int(b['npu0_tiles']),
                    npu1_delta=int(a['npu1_tiles'])-int(b['npu1_tiles']),low_a=a['low_slices'],low_b=b['low_slices']))
    table(BATCH/'admitted_pairs.csv',diffrows)
    oldfile=BATCH/'prior_evidence'
    oldfile.mkdir(exist_ok=True)
    for case in ['e75O-fixed28','e75HDn-fixed40','e75O-cpu-only','e75HDn-cpu-only']:
        s=C44/'runs'/case/'attempt-01'
        for f in ('config.ini','run.json','command.txt','receipt.json','segments_100us.csv','mapping.json','switches.tsv'):
            dest=oldfile/case/f
            dest.parent.mkdir(exist_ok=True)
            if not dest.exists():shutil.copyfile(s/f,dest)
            assert digest(s/f)==digest(dest)
    print('case and control receipts',len(cases),'baseline comparisons',len(rows))
def fingerprint():
    manifest=[]
    for f in sorted(BATCH.glob('*.csv')):
        if f.stem in ('csv_fingerprints','manifest') or f.stem.startswith('partial'):continue
        n,c,h=csvhash(f)
        manifest.append(dict(file=f.name,rows=n,cols=c,sha256=h))
    table(BATCH/'csv_fingerprints.csv',manifest)
    print('normalized tables',len(manifest))
if __name__=='__main__':receipts();fingerprint()
