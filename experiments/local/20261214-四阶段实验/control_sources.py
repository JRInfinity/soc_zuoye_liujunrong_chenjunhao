"""Attribute effective +4 events to the maximum-wait core. Distinguish repeated from switched cores."""
from collections import Counter,defaultdict
from itertools import groupby
from auditlib import DATA,keyed,read,write
from stage3_check import C1,C2
from feedback_check import unpack
from reference_check import slots_by_slice

def sources(draft=False):
    counts=defaultdict(Counter)
    rows=[]
    switches=[]
    for key,code in (('s3','3'),('s4a','4A'),('s4b','4B'),('warm','1B'),('gran','4C'),('switch','4E')):
        name=key+'_tracks.csv'
        if draft and not (DATA/name).exists():continue
        traces=keyed(name)
        metadata=[r for r in read(key+'_results.csv') if r.get('window','full68')=='full68']
        from precision import overlay
        overlay(code,metadata)
        for r in metadata:
            m=r.get('mode') or ('confirm1' if r['track']=='live' else 'replay')
            if m not in (C1,C2):continue
            ph=r['phase']
            case=r['case']
            p,flag,cpu=unpack(traces[case],680 if code=='4B' else 340)
            slots=slots_by_slice(p)
            if code=='1B':scope=r['warmup']
            elif code=='4E':scope=r['transition']
            elif code=='4C':scope=r["cycles"]+'-'+r["granularity"]
            elif code=='4A':scope='unseen' if int(r['seed_index']) else 'regression'
            elif code=='3':scope='development'
            else:scope='long'
            a=Counter()
            a['cases']=1
            a['intervals']=len(p)
            a['up_requests']=flag.count('U')
            a['low_slices']=int(r['low_slices'])
            a['slots']=sum(slots)
            assert a['slots']==int(r['slots'])
            bursts=[len(list(group)) for status,group in groupby(flag) if status=='U']
            a['up_bursts']=len(bursts)
            a['single_up_bursts']=bursts.count(1)
            for j in range(len(p)):
                high=flag[j]=='U'
                past=j>0 and flag[j-1]=='U'
                held=m==C2 and high and not past
                if held:a['filtered']+=1
                if j==len(p)-1:
                    if high and not held:a['last_eligible']+=1
                    continue
                move=p[j+1]-p[j]
                if high and not held and move==0:a['at_limit_before_end']+=1
                if move<0:a['faster']+=1
                if move!=4:continue
                assert high and (m==C1 or past)
                a['applied_up']+=1
                a['up_cpu'+cpu[j]]+=1
                if not past:continue
                switched=cpu[j]!=cpu[j-1]
                a['after_up']+=1
                a['different_dominant']+=int(switched)
                if switched:
                    switches.append(dict(stage=code,scope=scope,case=case,mode=m,prior_segment=j,current_segment=j+1,
                                         prior_core=cpu[j-1],current_core=cpu[j],period=p[j],next_period=p[j+1]))
            assert a['up_requests']==a['applied_up']+a['filtered']+a['at_limit_before_end']+a['last_eligible']
            assert a['applied_up']==sum(a['up_cpu'+str(i)] for i in range(4))
            if r.get('filtered_up'):assert int(r['filtered_up'])==a['filtered']
            if r.get('applied_up'):assert int(r['applied_up'])==a['applied_up']
            if m==C2:assert a['after_up']==a['applied_up']
            a['stream_up']=a['up_cpu1']+a['up_cpu3']
            counts[code,scope,m].update(a)
            rows.append((dict(stage=code,scope=scope,case=case,mode=m,phase=ph,policy=r['policy']),a))
    fields=['cases','intervals','slots','low_slices','up_requests','up_bursts','single_up_bursts','filtered','at_limit_before_end',
            'last_eligible','applied_up','faster','up_cpu0','up_cpu1','up_cpu2','up_cpu3','stream_up','after_up','different_dominant']
    def pack(meta,r):
        return dict(**meta,**{k:r[k] for k in fields})
    by_run=[pack(m,a) for m,a in rows]
    grouped=[pack(dict(stage=s,scope=q,mode=m),a) for (s,q,m),a in sorted(counts.items())]
    assert sum(x['different_dominant'] for x in grouped)==len(switches)
    write('control_by_run.csv',by_run)
    write('control_programs.csv',grouped)
    write('control_switched_core.csv',switches)
    print('Closed-loop controls:',len(by_run),'traces. Repeated U with a different maximum-wait CPU and applied +4:',len(switches))
    return grouped


if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    sources()
