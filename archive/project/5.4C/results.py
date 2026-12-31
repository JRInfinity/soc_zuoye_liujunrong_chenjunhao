"""SOC54C frozen, matched comparison; no writes to simulations or to earlier batches."""
from plan import *
from run import official
from audit import output,load
from base_scores import score
from native_support import table,csv_rows,open_raw
from collections import defaultdict,Counter
from fractions import Fraction
from statistics import median
from itertools import groupby
from archive_io import digest,now
def streak(a):return max((len(list(g)) for f,g in groupby(a,bool) if f),default=0)
def intsum(cols,field):return sum(int(d[field]) for d in cols)
def collect(partial=False):
    tested={c.name:c for c in mains() if official(c) and (output(c)/'audit.json').exists()}
    dest=BATCH
    if partial:
        dest=BATCH/'progress-tables'/str(len(tested));dest.mkdir(parents=True,exist_ok=True)
    else:assert len(tested)==60
    rows=[];masks=[];dec=[];bank=[];reg=[];slots=[]
    oldrefs={x['case']:x for x in csv_rows(OLD/'summary.csv')}
    for c in tested.values():
        if c.base_case not in tested:continue
        base=tested[c.base_case];r,mask=score(c,base);a=load(output(c)/'audit.json')
        if c.mode=='cpu-only':r['cpu_pass']=''
        seq=csv_rows(output(c)/'execution.csv')
        ints=csv_rows(output(c)/'segments_100us.csv')
        assert len(seq)==400 and all(int(x['period'])-c.period==int(x['pulse']) for x in seq)
        if historical(c):
            ref=historical(c).parent.name
            g=load(output(c)/'regression.json')
            assert not g['differences'] and g['native_segments']==400
            past=oldrefs[ref]
            for v in ('low_slices','low_core_slices','slots','grants','gate_idle','npu0_tiles','npu1_tiles','isp_loss','display_loss','pass40','max_gap0_us','max_gap1_us','cpu0_ratio','cpu1_ratio','cpu2_ratio','cpu3_ratio'):
                assert str(r[v])==past[v],(c.name,v,r[v],past[v])
            reg.append(dict(case=c.name,ref=ref,**{k:g[k] for k in ('snapshots','native_segments','native_fields','switches_equal','differences')},
                low=r['low_slices'],tiles=r['tiles'],prior_dir=g['reference']))
        r.update(b0=counts(c.addr)[0],b1=counts(c.addr)[1],origin='new',attempt=official(c).name,
            npu_requests=r['npu0_requests']+r['npu1_requests'],npu1_share=r['npu1_tiles']/r['tiles'] if r['tiles'] else '',
            **{x:a[x] for x in ['gate_windows','changes','windows_blocked','highs','pulses','rejected','exposure','recoveries']})
        r['block_us']=4 if c.mode.startswith('p') else 0
        r.update(eligibility_100us=395,p_missing=sum(not int(d['p_valid']) for d in seq[5:]),s_missing=sum(not int(d['s_valid']) for d in seq[5:]),
           block_reject=sum(d['reason']=='block' for d in seq),spacing_reject=sum(d['reason']=='spacing' for d in seq),
           budget_reject=sum(d['reason']=='cap' for d in seq),gate_closings=sum(x['changed']=='1' and x['gate']=='0' for x in seq),
           nongate_pulses=r['pulses']-r['exposure'],gate_only=r['gate_windows']-r['exposure'],
           unmodified=400-r['pulses']-r['gate_windows']+r['exposure'],min_gap=min([float(v) for v in [r['max_gap0_us'],r['max_gap1_us']] if v!=''],default=''),
           slot_phase_shifts=sum(z['second_slot']!=z['unmodified_second'] for z in seq))
        assert r['slot_phase_shifts']==r['pulses']+r['recoveries']
        if c.mode.startswith('s') or c.mode.startswith('ps'):assert r['pulses']+r['rejected']==r['highs']
        if c.mode.startswith('pm'):assert r['pulses']==load(pm_path(c))['n']
        for fld,goal in [('slots','slots'),('grants','grants'),('blocked','gate_idle'),('npu0','npu0_requests'),('npu1','npu1_requests'),('gate','gate_windows'),('pulse','pulses')]:
            assert intsum(seq,fld)==r[goal],(c.name,fld)
        assert r['slots']==r['grants']+r['natural_idle']+r['gate_idle']
        src=json.loads((official(c)/'probe_schema.json').read_text())['requestors']
        from gate_audit import select
        with open_raw(official(c),'probe.jsonl') as f:snaps=[select(json.loads(line),src) for line in f]
        for i,(x,y,mk) in enumerate(zip(seq,ints,mask['low_mask'],strict=True)):
            assert int(x['slice'])==int(y['slice'])==i+1
            x.update(mask=mk,low=int(mk!='0'),tiles0=y['npu0.completedTiles'],tiles1=y['npu1.completedTiles'],isp_loss=y['stream0.overflowLines'],display_loss=y['stream1.underflowLines'])
            dec.append(x)
            diff=[[b-a for a,b in zip(u,v)] for u,v in zip(snaps[i],snaps[i+1])]
            assert min(min(v) for v in diff)>=0
            bank.append(dict(case=c.name,slice=i+1,**{k:'|'.join(map(str,diff[h])) for h,k in enumerate(('c0','c1','c2','c3','n0','n1'))}))
            if x['pulse']=='1' or x['prev_period']!=x['period'] or x['changed']=='1':
                slots.append(x)
        masks.append(mask);rows.append(r)
    for name,v in [('summary',rows),('low_masks',masks),('decisions',dec),('bank_counts',bank),('regression',reg),('transition_events',slots)]:
        if v:table(dest/(name+'.csv'),v)
    print(now(),dest,'roles',len(rows),'history',len(reg),'windows',len(dec),flush=True)
    if partial:return
    assert len(reg)==20 and len(bank)==24000
    compare(rows,dec)
def compare(rows,dec):
    lookup={(r['addr'],r['mode']):r for r in rows}
    tracks=defaultdict(list)
    for d in dec:tracks[d['case']].append(d)
    cov=[];pairs=[];agg=[];match=[];interaction=[];equality=[]
    for m in PRIMARY[1:]+EXTRA:
        rr=[lookup[b,m] for b in LAYOUTS]
        cov.append(dict(mode=m,kind=rr[0]['kind'],**{k:sum(d[k] for d in rr) for k in ('pass20','pass40','pass80','pass_unlimited','cpu_pass','media_pass')},
                   lows='|'.join(str(d['low_slices']) for d in rr),max_low=max(d['low_slices'] for d in rr),
                   worst='|'.join(d['addr'] for d in rr if d['low_slices']==max(x['low_slices'] for x in rr)),worst_ipc=min(d['min_ipc'] for d in rr),
                   max_streak=max(d['longest_low_slices'] for d in rr),**{k:sum(d[k] for d in rr) for k in ('tiles','npu_requests','gate_windows','changes','highs','pulses','exposure','rejected','gate_idle')},
                   max_gap_us=max(max(d['max_gap0_us'],d['max_gap1_us']) for d in rr)))
    ps=[('ps40','p40'),('ps39','p39'),('ps39','p40'),('ps39','ps40')]
    for p in ('40','39'):
        ps+=[('ps'+p,m) for m in ['s'+p,'pm'+p,'fixed'+p,'fixed42']]+[('s'+p,'fixed'+p),('p'+p,'fixed'+p),('p'+p,'fixed42'),('pm'+p,'p'+p)]
    ps+=[('p39','p40'),('fixed39','fixed40'),('s39','s40')]
    for l,r in ps:
        joint=[]
        for b in LAYOUTS:
            x=lookup[b,l];y=lookup[b,r];a=tracks[x['case']];v=tracks[y['case']]
            ok=int(x['pass40'] and y['pass40'])
            if ok:joint.append((x,y))
            pairs.append(dict(lhs=l,rhs=r,layout=b,pass_l=x['pass40'],pass_r=y['pass40'],common=ok,
                  **{'delta_'+f:x[f]-y[f] for f in ['low_slices','low_core_slices','slots','grants','gate_windows','gate_idle','pulses','npu_requests','npu0_requests','npu1_requests','tiles','npu0_tiles','npu1_tiles','npu0_share','max_gap0_us','max_gap1_us','min_ipc','cpu0_ratio','cpu1_ratio','cpu2_ratio','cpu3_ratio']},
                  rel_tiles=x['tiles']/y['tiles']-1 if ok else '',gate_hamming=sum(i['gate']!=j['gate'] for i,j in zip(a,v)),
                  S_high_difference=sum(i['high']!=j['high'] for i,j in zip(a,v)),P_difference=sum(i['P']!=j['P'] for i,j in zip(a,v))))
        dx=sum(x['tiles'] for x,y in joint);dy=sum(y['tiles'] for x,y in joint)
        agg.append(dict(lhs=l,rhs=r,common=len(joint),b0='|'.join(str(x['b0']) for x,y in joint),
            new_fails='|'.join(str(lookup[b,l]['b0']) for b in LAYOUTS if not lookup[b,l]['pass40'] and lookup[b,r]['pass40']),
            recovered='|'.join(str(lookup[b,l]['b0']) for b in LAYOUTS if lookup[b,l]['pass40'] and not lookup[b,r]['pass40']),
            tiles_l=dx if joint else '',tiles_r=dy if joint else '',tiles_diff=dx-dy if joint else '',rel_tiles=dx/dy-1 if joint else '',
            grant_diff=sum(x['npu_requests']-y['npu_requests'] for x,y in joint) if joint else '',
            low_diff=sum(x['low_slices']-y['low_slices'] for x,y in joint) if joint else ''))
    for b in LAYOUTS:
        for p in ('40','39'):
            z,w,s,f,mp=[lookup[b,m+p] for m in ('ps','p','s','fixed','pm')]
            aa,bb=tracks[z['case']],tracks[mp['case']]
            u,v=[set(int(d['slice']) for d in a if d['pulse']=='1') for a in (aa,bb)]
            assert len(u)==len(v)
            assert list(sorted(v))==load(BATCH/'pm'/(mp['case']+'.json'))['windows']
            gate_delta=sum(i['gate']!=j['gate'] for i,j in zip(aa,bb))
            dr=z['npu_requests']-mp['npu_requests']
            match.append(dict(ps=z['case'],pm=mp['case'],n=len(u),overlap=len(u&v),overlap_share=len(u&v)/len(u) if u else 'NA',
                 informative=int(u!=v),gate_diff=gate_delta,auth_ps=z['npu_requests'],auth_pm=mp['npu_requests'],auth_diff=dr,
                 confounded=int(gate_delta!=0 or abs(dr)*100>mp['npu_requests']),low_ps=z['low_slices'],low_pm=mp['low_slices'],
                 ps_pass=z['pass40'],pm_pass=mp['pass40'],tiles_ps=z['tiles'],tiles_pm=mp['tiles'],
                 pm_sha256=digest(BATCH/'pm'/(mp['case']+'.json'))[1]))
            keys=['low_slices','tiles','npu_requests','pulses','gate_idle','min_ipc']
            interaction.append(dict(layout=b,B=p,**{k:z[k]-w[k]-s[k]+f[k] for k in keys},
                 common=int(all(i['pass40'] for i in [z,w,s,f])),pulse_hamming=sum(i['pulse']!=j['pulse'] for i,j in zip(aa,tracks[s['case']])),
                 gate_hamming=sum(i['gate']!=j['gate'] for i,j in zip(aa,tracks[w['case']]))))
            for left,right in [(w,f),(z,s),(z,mp)]:
                if all(x['gate']==y['gate'] and x['pulse']==y['pulse'] for x,y in zip(tracks[left['case']],tracks[right['case']])):
                    A=load(BATCH/left['run']/'receipt.json');B=load(BATCH/right['run']/'receipt.json')
                    def h(r,n):return next(t['raw_sha256'] for t in r['raw'] if t['raw_file']==n)
                    for name in ('probe.jsonl','openings.jsonl','switches.tsv'):
                        assert h(A,name)==h(B,name),(left['case'],right['case'],name)
                    equality.append(dict(case_a=left['case'],case_b=right['case'],windows=400,raw_probe_sha256=h(A,'probe.jsonl'),openings_sha256=h(A,'openings.jsonl')))
    for n,v in [('coverage',cov),('pairs',pairs),('common',agg),('pm_match',match),('interaction',interaction),('equivalent',equality)]:
        if v:table(BATCH/(n+'.csv'),v)
    print('PM pairs',len(match),'confounded',sum(x['confounded'] for x in match),'same trajectory checks',len(equality))
if __name__=='__main__':
    import sys
    collect('--partial' in sys.argv)
