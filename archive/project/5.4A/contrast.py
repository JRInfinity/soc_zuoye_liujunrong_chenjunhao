"""No lookahead: compare the performed experiments only. Never feeds the driver."""
from banks import *
from itertools import combinations
from archive_io import digest
def units(xs,k):return sum(int(z[k]) for z in xs)
def frac(x,y):return float(F(x,y)) if y else ''
def q(x,k):return int(x[k])
def same_test(a,b):
    return all(a[k]==b[k] for k in ['A','A_exact','D0','P_full','low_slices','low_core_slices','npu0_tiles','npu1_tiles','max_gap0_us','max_gap1_us','slots','grants','isp_loss','display_loss']+[f'cpu{i}_inst' for i in range(4)])
def physical(c):
    src=official(c)
    with open_raw(src,'probe.jsonl') as f:
        hashes=[]
        for line in f:
            r=json.loads(line)
            sub={k:r[k] for k in ('tick','gate','cpu','npu','stream','memory','banks','evict','request_state')}
            hashes.append(hashlib.sha256(json.dumps(sub,separators=(',',':'),sort_keys=True).encode()).hexdigest())
    assert len(hashes)==401
    return hashes
def compare(require=True):
    rs=csv_rows(BATCH/'summary.csv')
    rows={(r['addr'],r['mode']):r for r in rs}
    assert len(rows)==45
    ratios=[];pair=[];validation=[];isolation=[];eq=[];pres=[];stage=[]
    modes=PRIMARY[1:]+EXTRA
    hm={c.name:physical(c) for c in mains() if c.mode!='cpu-only'}
    for addr in LAYOUTS:
        base=rows[addr,'fixed40']
        for m in ACTIVE:
            a=rows[addr,m]
            n=sum(i!=j for i,j in zip(hm[base['case']][:6],hm[a['case']][:6]))
            assert n==0,(a['case'],n)
            assert a['action_code'][:5]=='-----'
            pres.append(dict(case=a['case'],reference=base['case'],matching_initial_and_5_ends=6,differences=n,
                             start_tick=EPOCH,decision_tick=EPOCH+500*US))
        for x,y in combinations(modes,2):
            a=rows[addr,x]; b=rows[addr,y]
            if a['initial_period']!=b['initial_period']:continue
            code=a['action_code'];ref=b['action_code'];diff=sum(i!=j for i,j in zip(code,ref))
            same=diff==0
            z=sum(i!=j for i,j in zip(hm[a['case']],hm[b['case']]))
            if same:
                assert not z and same_test(a,b),(addr,x,y,z)
                for f in ['segments_100us.csv','overlap_100us.csv','bank_service.csv.gz']:
                    if f=='overlap_100us.csv':continue
                    def sig(m):
                        src=output(Case(addr,m))/f
                        return digest(src,gzip.open if f.endswith('.gz') else open)[1]
                    assert sig(x)==sig(y),(addr,x,y,f)
            eq.append(dict(addr=addr,m1=x,m2=y,action_differences=diff,enable_differences=sum(i!=j for i,j in zip(a['gate_code'],b['gate_code'])),
               physical_snapshots=401,different_snapshots=z,equal_actions=int(same),matched_if_equal=int(not z) if same else ''))
        a,b=rows[addr,'prr'],rows[addr,'pd']
        delta=sum(i!=j for i,j in zip(a['gate_code'],b['gate_code']))
        isolation.append(dict(addr=addr,prr_enabled=a['gate_windows'],pd_enabled=b['gate_windows'],different_enables=delta,need_extra=int(bool(delta))))
        for m in modes:
            c=Case(addr,m);s=csv_rows(output(c)/'paired_100us.csv')
            for name,l,h in [('open_start',0,5),('after_first_decision',5,400)]:
                vals=s[l:h]
                stage.append(dict(case=c.name,phase=name,start_us=l*100,end_us=h*100,low=units(vals,'low'),
                    tiles0=units(vals,'npu0'),tiles1=units(vals,'npu1'),slots=units(vals,'slots'),grants=units(vals,'grants'),
                    blocked=units(vals,'blocked'),isp_loss=units(vals,'isp_loss'),display_loss=units(vals,'display_loss')))
    table(BATCH/'activation_pairs.csv',isolation)
    if require:assert not any(i['need_extra'] for i in isolation),'Run registered direction isolation before release'
    table(BATCH/'schedule_equivalence.csv',eq);table(BATCH/'common_prefix.csv',pres);table(BATCH/'startup.csv',stage)
    for m in modes:
        r=[rows[k,m] for k in LAYOUTS]
        ratios.append(dict(mode=m,layouts=len(r),**{k:units(r,k) for k in ('cpu_pass','media_pass','pass_unlimited','pass80','pass40','pass20','tiles','npu0_tiles','npu1_tiles','npu_requests','gate_windows','changes','decisions','only0','only1','rr','missing','abstain')},
                           low_by_layout=pipe(z['low_slices'] for z in r),fails=pipe(z['addr'] for z in r if not q(z,'pass40')),
                           max_gap_us=max(float(z[k]) for z in r for k in ('max_gap0_us','max_gap1_us'))))
    for new,ref in [('prr','alt'),('prr','arr'),('prr','fixed40'),('prr','fixed42'),('pd','prr'),('pd','arr'),('pd','alt'),('arr','alt'),('alt','fixed42'),('prr80','prr'),('prr90','prr')]:
        valid=[];added=[];lost=[]
        for addr in LAYOUTS:
            a,b=rows[addr,new],rows[addr,ref]
            ok=q(a,'pass40') and q(b,'pass40')
            if ok:valid.append((a,b))
            if q(a,'pass40')>q(b,'pass40'):added.append(addr)
            if q(a,'pass40')<q(b,'pass40'):lost.append(addr)
            za,zb=q(a,'npu_requests'),q(b,'npu_requests')
            pair.append(dict(addr=addr,mode=new,ref=ref,pair_pass=ok,passed_new=a['pass40'],passed_ref=b['pass40'],npu_grants_new=za,npu_grants_ref=zb,
                grant_diff=za-zb,grant_relative=frac(abs(za-zb),min(za,zb)),over_one_pct=int(100*abs(za-zb)>min(za,zb)),low_new=a['low_slices'],low_ref=b['low_slices'],
                new_tiles=a['tiles'],ref_tiles=b['tiles'],relative_tiles=frac(q(a,'tiles')-q(b,'tiles'),q(b,'tiles')) if ok else '',
                **{f'change_{k}':float(a[k])-float(b[k]) for k in ['npu0_tiles','npu1_tiles','max_gap0_us','max_gap1_us','npu0_share']+[f'cpu{i}_ratio' for i in range(4)]}))
        u,v=([i[k] for i in valid] for k in (0,1))
        s,t=units(u,'tiles'),units(v,'tiles')
        validation.append(dict(mode=new,ref=ref,common=len(valid),added=pipe(added),lost=pipe(lost),common_tiles=s,ref_tiles=t,
                  delta=s-t if valid else '',common_ratio_delta=frac(s-t,t),all_layouts=int(len(valid)==5)))
    table(BATCH/'coverage.csv',ratios);table(BATCH/'pairs.csv',pair);table(BATCH/'contrast.csv',validation)
    print('common initial 500us checks',len(pres),'equivalent mode pairs',sum(x['equal_actions'] for x in eq),'trajectory isolations',sum(x['need_extra'] for x in isolation))
if __name__=='__main__':compare()
