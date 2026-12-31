"""Reconstruct 68-ms evidence from cumulative differences per 100 us and integer CPU counters."""
from auditlib import read,keyed,write,eq,tiles,passed
from itertools import groupby,accumulate,product
import math
import re
from stage1_check import R,G,PHASES
from stage3_check import C1,C2

F,A,B="full68","first34","last34"
BOUNDS={F:(0,680),A:(0,340),B:(340,680)}


def terminal_fields():
    """The short CPU-only run exits at snapshot 340. The 68-ms CPU-only run does not."""
    data=keyed('s4b_tag_cleanup.csv',('stat',))
    host={'hostSeconds','hostTickRate','hostInstRate','hostOpRate'}
    assert len(data)==29 and host<=data.keys()
    changes={}
    for stat,v in data.items():
        if stat in host:continue
        key=re.fullmatch(r'system\.(cpu[0-3]\.[di]cache|l2cache)\.tags\.(totalRefs|sampledRefs|avgRefs)',stat)
        assert key,stat
        loc,col=key.groups()
        changes.setdefault(loc,{})[col]=[float(v[k]) for k in ('long_prefix_340','short_final_340')]
    assert len(changes)==9
    diagnostics=[]
    for loc,f in sorted(changes.items()):
        a,b=f['sampledRefs']
        m,n=f['totalRefs']
        cap=4096 if loc=='l2cache' else (1024 if 'dcache' in loc else 256)
        assert 0<b-a<=cap and n-m>=b-a
        if 'icache' not in loc:assert int(b-a)==cap
        if 'avgRefs' in f:
            for raw,total,count in zip(f['avgRefs'],(m,n),(a,b),strict=True):
                if count:assert abs(total/count-raw)<0.00000051
                else:assert total==0 and math.isnan(raw)
        else:assert m==a and n==b
        diagnostics.append(dict(cache=loc,capacity_in_lines=cap,extra_sampled_refs=int(b-a),
                                extra_total_refs=int(n-m),avg_changed=int('avgRefs' in f)))
    write('s4b_cache_deltas.csv',diagnostics)
    return diagnostics


def outline(z):
    """No assumption about sub-slice order. The first and last endpoints clip the window."""
    assert len(z)>0 and min(z)>=0
    width=100.0
    n=len(z)
    hits=[j for j,count in enumerate(z) if count>0]
    empty=max((len(list(g)) for nonzero,g in groupby(z,lambda n:n>0) if not nonzero),default=0)
    if not hits:return n,n*width,n*width
    # In an interval of K consecutive slices, q completions divide the time into q+1 gaps.
    # At least one of those gaps spans K*width/(q+1). A gap can straddle two occupied slices.
    dense=list(accumulate(z,initial=0))
    lower=max((j-i)*width/(dense[j]-dense[i]+1)
               for i in range(n) for j in range(i+1,n+1))
    upper=width*max(hits[0]+1,n-hits[-1],max((j-i+1 for i,j in zip(hits,hits[1:])),default=1))
    assert empty*width<=lower<=upper<=width*n
    return empty,lower,upper


def parts(counters):
    by=keyed('s4b_ipc_parts.csv',('case','window'))
    allcases={k[0] for k in by}
    names={k[0] for k in counters}
    assert len(allcases)==9 and len(by)==27 and len(names)==8 and names<=allcases
    control,=allcases-names
    older=keyed('s2_baselines.csv',('layout','cpu'))
    detail=[]
    for name in sorted(allcases):
        for core in range(4):
            vals={}
            for w in (F,A,B):
                r=by[name,w]
                inst,cycles=(int(r[f'cpu{core}_{s}']) for s in ('inst','cycles'))
                assert inst>0 and cycles>0
                vals[w]=inst,cycles
                base=by[control,w]
                b_i,b_c=(int(base[f'cpu{core}_{s}']) for s in ('inst','cycles'))
                ratio=(inst*b_c)/(cycles*b_i)
                if name==control and w==A:
                    eq(inst/cycles,older['original',str(core)]['ipc_34ms'])
                assert b_c==cycles
                if name!=control:eq(ratio,counters[name,w][f'cpu{core}_ratio'])
                detail.append(dict(case=name,cpu_only=int(name==control),cpu=core,window=w,
                                   inst=inst,cycles=cycles,ipc=inst/cycles,baseline_ipc=b_i/b_c,ratio=ratio))
            for j in range(2):assert vals[F][j]==vals[A][j]+vals[B][j]
    write('s4b_ipc_recomputed.csv',detail)


def matched():
    terminal_fields()
    counters=keyed('s4b_results.csv',('case','window'))
    raw=keyed('s4b_segments.csv')
    parts(counters)
    assert len(raw)==8 and len(counters)==24
    label={}
    summed={}
    proof=[]
    for name,r in raw.items():
        info=counters[name,F]
        k=(info['phase'],info['policy'],info['mode'])
        assert k not in label
        label[k]=name
        series=[list(map(int,r['tiles'+str(i)].split('|'))) for i in range(2)]
        assert all(len(q)==680 and min(q)>=0 for q in series)
        summed[name]=[x+y for x,y in zip(*series,strict=True)]
        for i,t in enumerate(series):
            left=max((j for j,v in enumerate(t[:340]) if v),default=None)
            right=next((j for j in range(340,680) if t[j]),None)
            crossing_max=((right if right is not None else 679)+1-(left if left is not None else 0))*100
            gapkey=f'max_gap{i}_us'
            fullgap=float(info[gapkey])
            firstgap=float(counters[name,A][gapkey])
            for w,(a,b) in BOUNDS.items():
                q=counters[name,w]
                z=t[a:b]
                assert sum(z)==int(q[f'npu{i}_tiles'])
                empty,low,hi=outline(z)
                hi=min(hi,fullgap)
                assert low<=hi+1e-6
                exact=q[gapkey]
                cause='reported' if exact else 'bounds_from_100us'
                if w==B and not exact and fullgap>max(firstgap,crossing_max):
                    exact=fullgap
                    cause='forced_by_crossing_bound'
                if exact!='':assert low-1e-6<=float(exact)<=hi+1e-6,(name,w,i,low,hi,exact)
                pc_lo=float(q[f'gap{i}_lower_us'])
                pc_hi=float(q[f'gap{i}_upper_us'])
                if w==B:
                    assert low>=pc_lo and hi<=pc_hi+1e-6 and pc_lo==100*empty
                    if exact!='':eq(pc_hi,exact)
                else:
                    eq(pc_lo,exact)
                    eq(pc_hi,exact)
                proof.append(dict(case=name,npu=i,window=w,tiles=sum(z),max_consecutive_zero=empty,
                                  lower_us=low,upper_us=hi,crossing_upper_us=crossing_max,
                                  exact_us=exact,source=cause))
    assert set(label)==set(product(PHASES,(R,G),(C1,C2)))
    points=[]
    late=[]
    effects=keyed('s4b_pairs.csv',('phase','kind','series','window'))
    check=keyed('s4b_directions_PC.csv',('contrast','phase','held'))
    assert len(check)==8
    for ph in PHASES:
        combos=[('G_minus_RT',m,label[ph,R,m],label[ph,G,m]) for m in (C1,C2)]
        combos.extend(('C2_minus_C1',p,label[ph,p,C1],label[ph,p,C2]) for p in (R,G))
        for kind,series,l,r in combos:
            meta=check[('G-RT' if kind=='G_minus_RT' else 'confirm2-confirm1'),ph,series]
            assert int(meta['opposite_half_signs'])==int(int(meta['first34_delta_tiles'])*int(meta['last34_delta_tiles'])<0)
            for w,(a,b) in BOUNDS.items():
                cum_l,cum_r=0,0
                vals=[]
                changes=[]
                last=0
                for j in range(a,b):
                    cum_l+=summed[l][j]
                    cum_r+=summed[r][j]
                    d=cum_r-cum_l
                    sign=(d>0)-(d<0)
                    if sign and last and last!=sign:changes.append(j+1)
                    if sign:last=sign
                    vals.append(d)
                    points.append(dict(phase=ph,kind=kind,series=series,window=w,absolute_slice=j+1,
                                       left_cumulative=cum_l,right_cumulative=cum_r,delta=d))
                row=effects[ph,kind,series,w]
                assert (int(row['left_tiles']),int(row['right_tiles']),int(row['tile_delta']))==(cum_l,cum_r,d)
                assert int(meta[w+'_delta_tiles'])==d
                if w in (F,B):
                    first=next((j for j,v in enumerate(vals) if v),None)
                    if first is not None:
                        assert int(meta[('' if w==F else 'last34_')+'first_nonzero_sign'])==((vals[first]>0)-(vals[first]<0))
                    assert meta[('' if w==F else 'last34_')+'first_sign_flip_slice']==(str(changes[0]) if changes else '')
                    if w==F:
                        assert int(meta['first_nonzero_slice'])==first+1 and int(meta['sign_flips'])==len(changes)
                        assert meta['first_sign_flip_after_midpoint']==next((str(i) for i in changes if i>340),'')
                late.append(dict(phase=ph,kind=kind,series=series,window=w,left=l,right=r,
                                 left_ahead_samples=sum(q<0 for q in vals),right_ahead_samples=sum(q>0 for q in vals),
                                 tied_samples=vals.count(0),lead_changes=len(changes),
                                 first_change_at_absolute_slice=changes[0] if changes else "",
                                 last_change_at_absolute_slice=changes[-1] if changes else "",
                                 most_negative=min(vals),most_positive=max(vals),final=d))
    assert len(points)==10880 and len(proof)==48 and len(late)==24
    write('s4b_gap_bounds.csv',proof)
    write('s4b_cumulative.csv',points)
    write('s4b_signs.csv',late)
    print('CPU integer counts, delivery by slice, gap bounds and crossings matched across all windows')
    return proof,late

if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    matched()
