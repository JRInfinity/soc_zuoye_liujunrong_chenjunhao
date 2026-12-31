"""Endpoint and phase contrasts for the five predeclared mechanisms. No fitting."""
from pathlib import Path
from collections import Counter,defaultdict
from itertools import groupby
from fractions import Fraction
from statistics import median
import gzip,json,csv,sys,io
ROOT=Path(__file__).resolve().parent
T=ROOT/('prelim' if '--partial' in sys.argv else 'tables')
NA='NA'
def records(path):
    with (gzip.open if path.suffix=='.gz' else open)(path,'rt',encoding='utf-8-sig') as f:
        yield from csv.DictReader(f)
def write(to,rows):
    if not rows:
        assert '--partial' in sys.argv;return
    with open(T/(to+'.csv'),'w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
        w.writeheader();w.writerows(rows)
def cat(a,b):
    return {('1','1'):'both',('1','0'):'lost',('0','1'):'rescued',('0','0'):'neither'}[a['pass40'],b['pass40']]
def sumv(rows,k):return sum(int(z[k]) for z in rows)
def tiles(s):return int(s['tiles'])
def req(s):return int(s['npu0_requests'])+int(s['npu1_requests'])
def pct(a,b):return 100*(a-b)/b if b else NA
def compare(rows,grp):
    matrix={r['case']:r for r in rows}
    inputs=[r['input'] for r in rows if r['role']=='U']
    pairs=[];cov=[];agg=[];equal=[]
    roles='F40 P40 P12 Boost Joint'.split()
    for role in roles:
        z=[r for r in rows if r['role']==role];assert len(z)==len(inputs)
        cov.append(dict(group=grp,role=role,inputs=len(z),**{k:sumv(z,k) for k in ('pass20','pass40','pass80','pass_unlimited','cpu_pass','media_pass')},
              max_low=max(int(q['low_slices']) for q in z),fail='|'.join(x['input'] for x in z if not int(x['pass40'])) or '-'))
    checks=[(r,'Joint') for r in ('P12','Boost','P40','F40')]
    for ar,br in checks:
        start=len(pairs);before=[];after=[]
        for key in inputs:
            a,b,u=(matrix[key+'-'+role] for role in (ar,br,'U'))
            assert a['base_case']==b['base_case']==u['case']
            state=cat(a,b);both=state=='both'
            if both:before.append(a);after.append(b)
            pairs.append(dict(group=grp,input=key,reference=ar,candidate=br,overlap=state,
              low_ref=a['low_slices'],low_new=b['low_slices'],low_diff=int(b['low_slices'])-int(a['low_slices']),
              cpu0_delta_pp=100*(int(b['cpu0_inst'])-int(a['cpu0_inst']))/int(u['cpu0_inst']),
              min_delta_pp=100*(float(b['min_ipc'])-float(a['min_ipc'])),
              npu_grants_ref=req(a),npu_grants_new=req(b),grants_pct=pct(req(b),req(a)),flow_confounded=int(abs(req(b)-req(a))*100>req(a)),
              blocked_diff=int(b['gate_idle'])-int(a['gate_idle']),
              work2_ref=int(a['useful2'])/int(u['useful2']),work2_new=int(b['useful2'])/int(u['useful2']),
              useful_ref=int(a['useful'])/int(u['useful']),useful_new=int(b['useful'])/int(u['useful']),
              calc_ref=int(a['work_IntMult'])/int(u['work_IntMult']) if int(u['work_IntMult']) else NA,
              calc_new=int(b['work_IntMult'])/int(u['work_IntMult']) if int(u['work_IntMult']) else NA,
              common_tile_diff=tiles(b)-tiles(a) if both else NA,common_pct=pct(tiles(b),tiles(a)) if both else NA,
              **{f'device{i}_delta':int(b[f'npu{i}_tiles'])-int(a[f'npu{i}_tiles']) if both else NA for i in range(2)},
              **{f'gap{i}_us_delta':float(b[f'max_gap{i}_us'])-float(a[f'max_gap{i}_us']) if both else NA for i in range(2)}))
        group=pairs[start:]
        x,y=sum(map(tiles,before)),sum(map(tiles,after))
        agg.append(dict(group=grp,reference=ar,candidate=br,ref_pass=sum(r['overlap'] in ('both','lost') for r in group),
             new_pass=sum(r['overlap'] in ('both','rescued') for r in group),both=len(before),
             rescued='|'.join(r['input'] for r in group if r['overlap']=='rescued') or '-',
             lost='|'.join(r['input'] for r in group if r['overlap']=='lost') or '-',
             ref_tiles=x or NA,new_tiles=y or NA,pct=pct(y,x),
             **{q+'_'+k:sumv(g,k) if g else NA for q,g in [('ref',before),('new',after)] for k in ['npu0_tiles','npu1_tiles','gate_idle','npu0_requests','npu1_requests']}))
    return cov,pairs,agg
def phase_delays(name,windows):
    path=ROOT/meta[name]['run'];out=[]
    with (path/'cpu0_phase.tsv').open() as f:marks=list(csv.DictReader(f,delimiter='\t'))
    assert len(marks)==int(meta[name]['cpu0_marks'])
    rel={}
    if (path/'release_witness.jsonl').is_file():
        rel={q['decision_t']*1000000+30_000_000_000:q['slot'] for q in map(json.loads,(path/'release_witness.jsonl').read_text().splitlines())}
    for idx,mark in enumerate(marks[1:],1):
        t=int(mark['actual_tick'])
        end=int(marks[idx+1]['actual_tick']) if idx<len(marks)-1 else 70_000_000_000
        state=mark['state']
        target=12 if state=='stream' else 0
        w0=next(z for z in windows if int(z['begin_tick'])<t<=int(z['end_tick']))
        eligible=[z for z in windows if t<=int(z['begin_tick'])<end]
        first=next((z for z in eligible if int(z['width'])==target),None)
        status='already' if int(w0['width'])==target else 'entered' if first else 'absent'
        t1=t if status=='already' else int(first['begin_tick']) if first else None
        t2=None
        if status=='entered':
            t2=(int(first['first_block_tick']) if target and first['first_block_tick'] else rel.get(t1))
            if t2 and not t1<t2<end:t2=None
        old=int(w0['width']);seq=[old]+[int(z['width']) for z in eligible]
        out.append(dict(case=name,idx=idx,state=state,t0_ps=t,nominal_ps=mark['target_tick'],initial=old,target=target,
            status=status,policy_ps=t1 or NA,local_witness_ps=t2 or NA,
            delay_us=(t1-t)/1e6 if t1 else NA,slot_delay_us=(t2-t1)/1e6 if t2 else NA,
            switches=sum(a!=b for a,b in zip(seq,seq[1:])),flips_after_target=sum(a==target and b!=target for a,b in zip(seq,seq[1:])),
            previous_mask=w0['mask'],widths='|'.join(map(str,seq))))
    return out
def explore():
    latency=[];short=[];summary=[];same=[];phase=[]
    bycase={};dual=[];neg=[];latest={}
    for name,g in groupby(records(T/'windows.csv.gz'),lambda z:z['case']):
        w=list(g);assert len(w)==400
        bycase[name]=w
        m=meta[name];x=[(a,b) for a,b in zip(w,w[1:]) if int(a['slice'])>=5]
        flags=[int(b['matched']) for a,b in x]
        widths=[int(z['width']) for z in w]
        rev=sum(a==c and a!=b for a,b,c in zip(widths,widths[1:],widths[2:]))
        summary.append(dict(case=name,valid=sum(a['P']!=NA for a,b in x),high=sum(bool(i) for i in flags),
            multi=sum(i.bit_count()>1 for i in flags),non0=sum(bool(i&14) for i in flags),
            quiet=sum(bool(int(b['matched'])) and b['matched']==b['quiet'] for a,b in x),
            dense=sum(bool(int(b['dense'])) for a,b in x),instant_reversals=rev,**{k:m[k] for k in ('width0','width4','width8','width12','width_changes','gate_changes','gate_idle','windows_blocked','mask0_us','mask1_us')}))
        if m['role']=='U' and m['group']!='chain':
            ident=m['input'].rsplit('-',1)[0]
            if ident in latest:
                base=latest[ident]
                fields=['cpu%d_%s'%(i,k) for i in range(4) for k in ('inst','cycles','targets','target_ticks')]+['bank%d'%i for i in range(4)]
                diff=sum(r[k]!=s[k] for r,s in zip(bycase[base],w) for k in fields)
                neg.append(dict(base=base,other=name,n=400,fields=len(fields),differences=diff))
                assert not diff,(name,base,diff)
            latest[ident]=name
        if m['group']=='dual' and m['role']!='U':
            joint=[b for a,b in x if (int(b['matched'])&5)==5]
            def hits(q,k):return (int(q[k])&5)
            dual.append(dict(case=name,n=len(x),both=len(joint),m0=sum(t&1 for t in flags),m2=sum(bool(t&4) for t in flags),
                q0=sum(hits(b,'quiet')&1 for b in joint),q2=sum(bool(hits(b,'quiet')&4) for b in joint),d0=sum(hits(b,'dense')&1 for b in joint),d2=sum(bool(hits(b,'dense')&4) for b in joint),
                both_quiet=sum(hits(b,'quiet')==5 for b in joint),quiet_dense=sum((hits(b,'quiet'),hits(b,'dense')) in [(1,4),(4,1)] for b in joint),
                w0=sum(b['width']=='0' for b in joint),w4=sum(b['width']=='4' for b in joint),w12=sum(b['width']=='12' for b in joint)))
        if m['group']=='phase':
            latency+=phase_delays(name,w)
            for state in ['compute','mixed','stream']:
                h=[z for z in w if z['cpu0_state']==state];base=[z for z in bycase[m['base_case']] if z['cpu0_state']==state]
                assert len(h)>0
                phase.append(dict(case=name,state=state,n=len(h),bad=sum(z['mask']!='0' for z in h),bad0=sum(int(z['mask'],16)&1 for z in h),
                 **{f'w{v}':sum(int(z['width'])==v for z in h) for v in (0,4,8,12)},
                 blocked=sumv(h,'blocked'),n0=sumv(h,'npu0'),n1=sumv(h,'npu1'),tiles0=sumv(h,'tiles0'),tiles1=sumv(h,'tiles1'),
                 effective_width_us=sumv(h,'width')*5,read=sumv(h,'reads0'),targets=sumv(h,'targets0'),
                 work_store=sumv(h,'work_stores'),work_mul=sumv(h,'work_IntMult'),inst=sumv(h,'cpu0_inst'),uinst=sumv(h,'base_cpu0_inst'),
                 u_class_disagree=sum(bycase[m['base_case']][int(z['slice'])-1]['cpu0_state']!=state for z in h)))
    for key in sorted({z['input'] for z in meta.values()}):
        sets=defaultdict(list)
        for z in [v for v in meta.values() if v['input']==key and v['role']!='U']:
            sets[tuple(q['width'] for q in bycase[z['case']])].append(z['case'])
        for names in sets.values():
            for n in names[1:]:
                a,b=names[0],n
                more=('case','role','mask','base_case','first_block_tick','first_block_npu')
                for k,(r,s) in enumerate(zip(bycase[a],bycase[b])):
                    bad=[f for f in r if f not in more and r[f]!=s[f]]
                    assert not bad,(a,b,k,bad)
                    assert r['mask']==s['mask']
                same.append(dict(reference=a,other=b,windows=400,counters_equal=1))
    for (case,state),g in groupby(sorted(latency,key=lambda z:(z['case'],z['state'])),lambda z:(z['case'],z['state'])):
        l=list(g);v=[z['delay_us'] for z in l if z['status']=='entered'];actual=[z['slot_delay_us'] for z in l if z['slot_delay_us']!=NA]
        short.append(dict(case=case,state=state,episodes=len(l),entered=len(v),already=sum(z['status']=='already' for z in l),absent=sum(z['status']=='absent' for z in l),med_us=median(v) if v else NA,min_us=min(v) if v else NA,max_us=max(v) if v else NA,witness=len(actual),witness_med_us=median(actual) if actual else NA,departures=sumv(l,'flips_after_target')))
    for file,data in [('negative',neg),('dual',dual),('activity',summary),('phase_actual',phase),('phase_changes',latency),('lag',short),('identical_widths',sorted(same,key=lambda z:z['other']))]:write(file,data)
if __name__=='__main__':
    rows=list(records(T/'summary.csv'));meta={z['case']:z for z in rows};assert len(meta)==192 or '--partial' in sys.argv
    coverage=[];allpairs=[];aggs=[]
    for grp in ('chain','phase','stream','dual','all'):
        selection=[r for r in rows if grp=='all' or r['group']==grp]
        if not selection:continue
        cv,pl,ag=compare(selection,grp);coverage.extend(cv);aggs.extend(ag)
        if grp!='all':allpairs+=pl
    write('coverage',coverage);write('pairs_full',allpairs);write('aggregate',aggs)
    explore()
    print('PASS mechanism inputs',len(rows)//6)
