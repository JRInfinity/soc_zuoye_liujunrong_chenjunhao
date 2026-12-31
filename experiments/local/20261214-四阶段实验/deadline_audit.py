"""Validate the four line deadlines directly from the captured simulator output."""
from collections import Counter
from auditlib import ROOT,read,write,keyed,passed
from reference_check import slots_by_slice

NAME='confirm2-original-guard1024'
PERIOD=100_000_000 # ps
WIDTH=5760


def events():
    controls=('self','shuffle')
    original=keyed('s3b_results.csv',('source_case','control'))
    u,v=(original[NAME,mode] for mode in controls)
    assert passed(u) and not passed(v)
    assert float(v['min_ipc'])>=.9 and v['isp_loss']=='0' and v['display_loss']=='4'
    assert u['slots']==v['slots']=='991973'
    ticks={int(a['roi_start']) for a in read('s2_baselines.csv') if a['layout']=='original'}
    t0,=ticks
    assert t0==18_495_144_000
    evidence=(ROOT/'执行记录'/'03B-视频失约-台式机回执.txt').read_text(encoding='utf-8').splitlines()
    lines=[dict(kv.split('=',1) for kv in row.split()[1:]) for row in evidence if row.startswith('STREAM_LINE ')]
    raw=read('s3b_display_events.csv')
    assert len(lines)==len(raw)==4
    for a,b in zip(lines,raw,strict=True):assert dict(case=v['case'],**a)==b
    source=keyed('s3b_inputs.csv',('source_case','control'))
    p={mode:list(map(int,source[NAME,mode]['permuted'].split('|'))) for mode in controls}
    slots={k:slots_by_slice(p[k]) for k in controls}
    assert Counter(p['self'])==Counter(p['shuffle']) and p['self'].count(44)==54
    rec=keyed('s3b_loss_slices.csv',('control','slice'))
    assert len(rec)==8
    logs=[]
    failure=Counter()
    for q in raw:
        assert q['source']=='system.stream1' and q['event']=='underflow'
        assert q['tick']==q['deadline'] and int(q['queue'])==3
        t=int(q['deadline'])-t0
        start=int(q['ready'])-t0
        j,t_after=divmod(t,PERIOD)
        assert 1<=j<340 and 0<t_after<PERIOD and start<j*PERIOD<t
        line=int(q['line'])
        # Display is prefetched for the 50us warm-up before the 34ms window.
        assert abs(t - (line+1)*10**12/(75*1080))<2
        assert abs(t-start-3*10**12/(75*1080))<2
        ratio={}
        for mode in controls:
            seen=rec[mode,str(j+1)]
            period,prior=p[mode][j],p[mode][j-1]
            n=slots[mode][j]
            assert int(seen['period'])==period and int(seen['slots'])==n
            assert int(seen['display_loss'])==int(mode=='shuffle')
            ratio.update({mode+'_previous':prior,mode+'_period':period,mode+'_slots':n,
                          mode+'_display_new':int(seen['display_requests'])})
        assert ratio['shuffle_period']==44
        ch=(ratio['shuffle_previous'],ratio['shuffle_period'])
        failure[ch]+=1
        issue,done=int(q['issued']),int(q['received'])
        assert done<WIDTH and 0<=done<=issue<=WIDTH and done%64==issue%64==0
        unselected=(WIDTH-issue)//64
        no_response=(issue-done)//64
        assert unselected+no_response+done//64==90
        logs.append(dict(case=v['case'],line=line,slice=j+1,ready_us=start/1e6,
                    deadline_us=t/1e6,elapsed_in_slice_us=t_after/1e6,**ratio,
                    selected_B=issue,responded_B=done,not_granted=unselected,granted_no_response=no_response,
                    missing_fragments=unselected+no_response,fully_granted=int(issue==WIDTH)))
    transitions=[]
    for mode in controls:
        freq=Counter(zip(p[mode],p[mode][1:]))
        for (before,after),n in sorted(freq.items()):
            count=failure[before,after] if mode=='shuffle' else 0
            transitions.append(dict(case=original[NAME,mode]['case'],control=mode,
                                  previous=before,period=after,step=after-before,occurrences=n,
                                  entry_into_peak=int(before!=44 and after==44),display_losses=count))
    for mode in controls:
        view=[r for r in transitions if r['control']==mode]
        assert sum(r['occurrences'] for r in view)==339
        assert sum(r['display_losses'] for r in view)==int(original[NAME,mode]['display_loss'])
    write('s3b_missed_deadlines.csv',logs)
    write('s3b_period_transitions.csv',transitions)
    print('Four missed lines, transitions and counts:',dict(failure),'already selected all fragments:',sum(t['fully_granted'] for t in logs))
    return logs,transitions


if __name__=='__main__':
    if not __debug__:raise RuntimeError("Use without -O")
    events()
