"""Derive offline controls with identical opportunities, and optionally identical transition counts.
No outcomes, losses, IPC, or tile counts are used to order the slices.
"""
from collections import Counter,defaultdict
from hashlib import sha256
from auditlib import read,write
from reference_check import slots_by_slice

VERSION='soc3b-v1'


def order_hash(q):
    return sha256((VERSION+'|'+format(q,'03d')).encode('ascii')).hexdigest()


def digest_list(a):
    return sha256(','.join(str(x) for x in a).encode('ascii')).hexdigest()


def graph(periods,strict=True):
    assert len(periods)==340 and periods[0]==24
    due=16
    prev=24
    edges=[]
    for p in periods:
        assert p%4==0 and 8<=p<=68 and (not strict or abs(p-prev)<=4) and 0<due<=prev
        # due is the first slot inside this interval, measured from its start in ns.
        n=1+(100_000-due)//p
        end=due+n*p-100_000
        edges.append(((due,prev),(end,p),n) if strict else (due,end,n))
        due,prev=end,p
    assert slots_by_slice(periods)==[c for a,b,c in edges]
    return edges


def permute(periods,strict):
    edges=graph(periods,strict)
    adj=defaultdict(list)
    # Each edge ID starts at 1. Protect first and last slice.
    for j in range(2,340):
        a,b,n=edges[j-1]
        adj[a].append(j)
    for values in adj.values():values.sort(key=order_hash,reverse=True)
    # Hierholzer with a deterministic order for choosing outgoing edges.
    stack=[(edges[0][1],None)]
    rev=[]
    while stack:
        state,via=stack[-1]
        if adj[state]:
            j=adj[state].pop()
            stack.append((edges[j-1][1],j))
        else:
            stack.pop()
            if via is not None:rev.append(via)
    order=[1,*reversed(rev),340]
    assert sorted(order)==list(range(1,341)) and len(rev)==338
    out=[periods[j-1] for j in order]
    assert out[0]==periods[0] and out[-1]==periods[-1]
    scheduled=graph(out,strict)
    assert scheduled==[edges[j-1] for j in order]
    if strict:assert Counter(zip(periods,periods[1:]))==Counter(zip(out,out[1:]))
    assert Counter(zip(periods,slots_by_slice(periods)))==Counter(zip(out,slots_by_slice(out)))
    assert Counter(out)==Counter(periods) and Counter(slots_by_slice(out))==Counter(slots_by_slice(periods))
    assert scheduled[-1][1]==edges[-1][1]
    return order,out


def design():
    refs=[]
    tracks=[]
    for source,stage in (('s3_tracks.csv','3'),('s4a_tracks.csv','4A')):
        for r in read(source):
            key=r['case']
            if 'confirm2' not in key:continue
            p=list(map(int,r['periods'].split('|')))
            for choice in ('self','shuffle','strict'):
                strict=choice=='strict'
                order,q=permute(p,strict) if choice!='self' else (list(range(1,341)),p)
                same=sum(a==b for a,b in zip(p,q,strict=True))
                assert choice!='shuffle' or same<340
                original=slots_by_slice(p)
                changed=slots_by_slice(q)
                diff=0
                offsets=[0]
                for a,b in zip(original,changed,strict=True):
                    diff+=b-a
                    offsets.append(diff)
                assert diff==0
                refs.append(dict(source_stage=stage,source_case=key,control=choice,run=int(not strict or same!=340),
                                 algorithm=VERSION,segments=340,periods_changed=340-same,
                                 edge_positions_changed=sum(j!=idx for idx,j in enumerate(order,1)),
                                 total_slots=sum(original),final_due_ns=graph(p)[-1][1][0],
                                 min_cumulative_slot_delta=min(offsets),max_cumulative_slot_delta=max(offsets),
                                 jumps_gt4=sum(abs(a-b)>4 for a,b in zip(q,q[1:])),
                                 source_sha256=digest_list(p),permuted_sha256=digest_list(q),order_sha256=digest_list(order)))
                tracks.append(dict(source_case=key,control=choice,original='|'.join(map(str,p)),permuted='|'.join(map(str,q)),
                                   one_based_source_segments='|'.join(map(str,order))))
    assert len(refs)==60 and len({a['source_case'] for a in refs})==20
    assert len({a['permuted_sha256'] for a in refs})==sum(r['run'] for r in refs)==49
    write('s3b_design.csv',refs)
    write('s3b_inputs.csv',tracks)
    print('20 originals, 20 shuffled and 9 distinct strict controls. Plan SHA-256:',fingerprint(refs))
    return refs,tracks


def fingerprint(refs):
    lines=[f"{a['source_case']}|{a['control']}|{a['permuted_sha256']}" for a in refs if int(a['run'])]
    return sha256(('\n'.join(sorted(lines))+'\n').encode('ascii')).hexdigest()

if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    design()
