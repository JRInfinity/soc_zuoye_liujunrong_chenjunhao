"""Descriptive paired evidence only. Uses no new stimulus and does not call gem5."""
from verify import R,get,bycase,Path,F,load,data,Counter
from native_support import table
from collections import defaultdict
def main():
    rows=bycase('summary.csv')
    signals=defaultdict(list)
    for s in get('rolling.csv'):signals[s['case']].append(s)
    out=[];costs=[]
    for c,r in rows.items():
        if r['mode']=='cpu-only':continue
        z=signals[c]
        assert len(z)==395 and all(int(v['t_us'])==500+i*100 for i,v in enumerate(z))
        fixed=signals[r['input']+'-fixed40']
        opp=r['action_code'];act=r['gate_code']
        before=Path('analysis')/c/r['attempt']
        seq=get(before/'execution.csv')
        by_owner=Counter()
        gated=Counter()
        events=data(Path(r['run'])/'edges.jsonl')
        for (t,left,m,_,_,p),(t2,right,*_) in zip(events,events[1:]):
            if m:
                j=m-1
                gated[j]+=right[6]-left[6]
                by_owner[j]+=right[14+j]-left[14+j]
                assert m in [1,2] and p==40 and t2-t==4
        assert sum(by_owner.values())==int(r['gate_idle'])
        assert all(gated[j]==int(r['mask%d_us'%j])*25 for j in (0,1))
        q=Counter((s['direction'] if 'direction' in s else s['vote']) for s in z)
        before0,before1=(int(r['npu%d_requests'%j]) for j in (0,1))
        ph=Counter(a['action'] for a in seq)
        def delta(k):return sum(i[k]!=j[k] for i,j in zip(z,fixed))
        sig=[(F(x['A']),F(x['P'])) for x in z if x['A']!='NA']
        assert sig
        first=next((v for v in seq if v['first_block_tick']),None)
        out.append(dict(case=c,samples=len(sig),changes_after_first=sum(int(v['changed']) for v in seq[6:]),A_min=float(min(a for a,p in sig)),A_max=float(max(a for a,p in sig)),
          P_min=float(min(p for a,p in sig)),P_max=float(max(p for a,p in sig)),D0_changed= sum(a['D'].split('|')[0]!=b['D'].split('|')[0] for a,b in zip(z,fixed)),
          anyD_changed=delta('D'),vote_changed=delta('vote'),P_changed=delta('P'),A_changed=delta('A'),n_changed=delta('n'),
          mask0_slots=gated[0],mask1_slots=gated[1],blocked0=by_owner[0],blocked1=by_owner[1],blocked_fraction=sum(by_owner.values())/sum(gated.values()) if gated else '',
          first_blocked_us=(int(first['first_block_tick'])-25_000_000_000)/1e6 if first else '',
          npu_skew=abs(int(r['npu0_tiles'])-int(r['npu1_tiles']))/int(r['tiles']),lesser_share=min(float(r['npu0_share']),float(r['npu1_share'])),
          longest_gap_us=max(float(r['max_gap0_us']),float(r['max_gap1_us']))))
        if r['mode']=='pd':
            prr=rows[r['input']+'-prr']
            costs.append(dict(addr=r['addr'],from_case=prr['case'],to_case=c,common_pass=int(prr['pass40']==r['pass40']=='1'),
                activation_diff=sum(i!=j for i,j in zip(act,prr['gate_code'])),action_diff=sum(i!=j for i,j in zip(opp,prr['action_code'])),
                **{k+'_delta':float(r[k])-float(prr[k]) for k in ['cpu0_ratio','min_ipc','low_slices','npu0_share','npu1_share','max_gap0_us','max_gap1_us','npu0_tiles','npu1_tiles','tiles','npu0_requests','npu1_requests','npu_requests']}))
    table(R/'exposure.csv',out);table(R/'direction_cost.csv',costs)
    print('checked 40 mixed trajectories and 5 direction pairs')
if __name__=='__main__':main()
