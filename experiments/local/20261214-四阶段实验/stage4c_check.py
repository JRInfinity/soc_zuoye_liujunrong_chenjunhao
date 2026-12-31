"""Compare the machine's measured results to a cycle and bit reference.
The timing CSV is from gem5 event logs. None of its times are filled from the model.
"""
from auditlib import read,write,keyed,eq
from itertools import product
from collections import defaultdict,Counter
from npu_reference import generate,TESTS,PROFILES

GS=('block','row')


def check():
    exp={(r['dataset'],r['tile']):r for r in generate()}
    records=read('s4c_functional.csv')
    assert len(records)==28 and len({r['case'] for r in records})==14
    times=read('s4c_rows.csv')
    assert len(times)==128
    checks=[]
    conditions=set()
    by_key=defaultdict(list)
    old={}
    fresh={}
    for r in records:
        c=int(r["cycles"])
        name=r["dataset"]
        tile=int(r["tile"])
        pol=r["granularity"]
        assert c in PROFILES and pol in GS and tile in (0,1) and name in TESTS
        version='old' if r['case'].startswith('func-old-') else 'new'
        assert r['case']==f'func-{version}-{name}-c{c}-{pol}'
        assert r['output_sha256'].lower()==exp[name,tile]['output_sha256']
        assert int(r['errors'])==0
        started,done,ready,last,replied=(int(r[q]) for q in ('compute_start','compute_done','first_ready','last_ready','last_response'))
        assert done-started==1000*c
        first_cycle=c if pol=='block' else (16 if c==256 else 32)
        assert ready-started==1000*first_cycle
        assert last==done and ready<=replied and replied>=done
        if version=='new':
            first=int(r['first_selected'])
            assert ready<=first<=replied
            assert (first<done)==(int(r['early_writes'])>0)
            assert 0<=int(r['early_accepts'])<=int(r['early_writes'])<=15
            fresh[c,pol,name,tile]=r
            conditions.add((c,pol,name,tile))
        else:
            assert pol=='block' and name=='asymmetric' and not r['first_selected'] and not r['early_accepts']
            old[c,tile]=r
        if pol=='block':assert int(r['early_writes'])==0
        by_key[r["case"],tile].append(r)
        checks.append(dict(case=r["case"],version=version,dataset=name,tile=tile,cycles=c,granularity=pol,
                           output_digest_ok=1,compute_cycles=(done-started)//1000,first_ready_cycle=first_cycle,
                           first_write_offset_ps=first-started if version=='new' else '',
                           early_writes=int(r["early_writes"]) if version=='new' else '',
                           early_accepts=r['early_accepts'],finish_to_last_response_ps=replied-done))
    assert conditions==set(product(PROFILES,GS,TESTS,(0,1)))
    assert len(fresh)==24 and set(old)==set(product(PROFILES,(0,1)))
    for (c,tile),previous in old.items():
        nxt=fresh[c,'block','asymmetric',tile]
        for field in ('compute_start','compute_done','last_response','output_sha256'):
            assert previous[field]==nxt[field],(c,tile,field)
    for c,pol,ds in product(PROFILES,GS,TESTS):
        a,b=fresh[c,pol,ds,0],fresh[c,pol,ds,1]
        assert int(a['compute_done'])<=int(b['compute_start'])
    assert len(checks)==len(by_key)
    rows=defaultdict(list)
    for r in times:
        key=(r['case'],int(r['tile']))
        rows[key].append(r)
    assert len(rows)==8
    seen=set()
    audit=[]
    for key,table in rows.items():
        entry=by_key[key][0]
        assert entry['dataset']=='asymmetric' and entry['case'].startswith('func-new-')
        c=int(entry['cycles'])
        pol=entry['granularity']
        seen.add((c,pol,key[1]))
        ordered=sorted(table,key=lambda r:int(r["row"]))
        assert [int(r['row']) for r in ordered]==list(range(16))
        sel=[]
        beginning=int(entry["compute_start"])
        for j,row in enumerate(ordered):
            assert int(row["compute_start"])==beginning
            assert row["granularity"]==pol and int(row['cycles'])==c
            expect=c if pol=='block' else (16*(j+1) if c==256 else 32+j)
            ready,selected,accepted,ack=(int(row[f]) for f in ('ready','selected','accepted','response'))
            assert ready==beginning+expect*1000
            assert ready<=selected<=accepted<ack
            sel.append(selected)
            audit.append(dict(case=entry["case"],cycles=c,granularity=pol,tile=key[1],row=j,ready_cycle=expect,
                              selected_relative_ps=selected-beginning,early=int(selected<int(entry['compute_done'])),
                              accepted_relative_ps=accepted-beginning,early_accept=int(accepted<int(entry['compute_done'])),
                              response_relative_ps=ack-beginning,early_reply=int(ack<int(entry['compute_done'])),
                              lead_ps=max(0,int(entry['compute_done'])-selected),
                              ready_to_selected_ps=selected-ready,selected_to_accepted_ps=accepted-selected,
                              accepted_to_response_ps=ack-accepted))
        assert all(a<b for a,b in zip(sel,sel[1:]))
        assert sel[0]==int(entry['first_selected']) and max(int(r['response']) for r in ordered)==int(entry['last_response'])
        assert sum(x<int(entry["compute_done"]) for x in sel)==int(entry['early_writes'])
        assert sum(int(a['accepted'])<int(entry["compute_done"]) for a in ordered)==int(entry['early_accepts'])
        assert all(int(a['accepted'])<=int(b['selected']) for a,b in zip(ordered,ordered[1:]))
    assert seen==set(product(PROFILES,GS,(0,1)))
    # The in-flight cap applies to all reads and writes. This lower-bound audit
    # considers writes only. Tied responses are retired before accepting the next request.
    summary=[]
    for c,pol in product(PROFILES,GS):
        subset=[r for r in times if int(r['cycles'])==c and r['granularity']==pol]
        events=sorted((int(r[field]),delta) for r in subset for field,delta in (('accepted',1),('response',-1)))
        depth=peak=0
        for tick,delta in events:
            depth+=delta
            peak=max(peak,depth)
            assert 0<=depth<=8
        assert depth==0
        taken=[r for r in audit if (r['cycles'],r['granularity'])==(c,pol)]
        assert len(taken)==32
        for tile in (0,1):
            v=sorted((t for t in taken if t['tile']==tile),key=lambda t:t['row'])
            assert len(v)==16
            summary.append(dict(cycles=c,granularity=pol,tile=tile,first_ready_ns=v[0]['ready_cycle'],
                                first_selection_ns=v[0]['selected_relative_ps']/1000,
                                first_accept_ns=v[0]['accepted_relative_ps']/1000,
                                complete_ns=max(t['response_relative_ps'] for t in v)/1000,
                                early_write=sum(t['early'] for t in v),early_accept=sum(t['early_accept'] for t in v),
                                early_response=sum(t['early_reply'] for t in v),max_concurrent_writes_in_case=peak,
                                grant_wait_sum_ps=sum(t['ready_to_selected_ps'] for t in v),
                                port_wait_sum_ps=sum(t['selected_to_accepted_ps'] for t in v),
                                response_wait_sum_ps=sum(t['accepted_to_response_ps'] for t in v)))
    write('s4c_time_breakdown.csv',summary)
    write('s4c_values_checked.csv',checks)
    write('s4c_events_checked.csv',audit)
    for c,pol in product(PROFILES,GS):
        values=[t for t in audit if t["cycles"]==c and t["granularity"]==pol]
        print("NPU validation:",c,pol,sum(t["early"] for t in values),"early of",len(values),"writes")
    return conditions

if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    check()
