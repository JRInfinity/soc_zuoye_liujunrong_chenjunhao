"""Derive all 4.4C transitions and coincident slot counts from the choices, without raw gate snapshots."""
from checks import *
from directed import TAGGED,DYNAMIC,MODES,INPUTS,profile,gated
import json

PROBES=('active','probe','neutral')

def schedule(mode,choices):
    # Build a right-continuous schedule of the mask used *after* events at t.
    require(mode in MODES)
    if mode in DYNAMIC:
        require(set(choices)==set(range(int(mode=='bank'),40)))
    else:require(not choices)
    period=int(mode[5:]) if mode.startswith('fixed') else 24
    init=(period-50_000%period)*1000
    points=set(range(0,40_001,100))
    edges={}
    contact=together=0
    if mode in TAGGED:
        for epoch in range(40):
            base=epoch*1000
            if mode in PROBES:
                points.update(base+j for j in (10,60,70,120,130,180,190,240))
            for left,right,mask in gated(mode,epoch,choices.get(epoch,'a')):
                a=left+base;b=right+base
                require(0<=a<b<40000 and mask in (1,2,3))
                if a in edges:
                    require(a%1000==240 and mode in ('active','neutral') and edges[a]==0)
                    contact+=1
                edges[a]=mask
                edges[b]=0
                points.update((a,b))
    prev=0
    changed=[]
    boundary=0
    for t,mask in sorted(edges.items()):
        if mask!=prev:
            changed.append([t,mask])
            boundary+=int(t!=0 and (50000+t*1000)%period==0)
            together+=int(bool(mask and prev))
        prev=mask
    require(prev==0)
    # Verify the integrated effective dose with a second sweep over actual state changes.
    times=[0,0];slots=[0,0]
    for (begin,m),(end,other) in zip(changed,changed[1:]):
        count=(end*1000+50000)//period-(begin*1000+50000)//period
        for i in range(2):
            if m&(1<<i):
                slots[i]+=count;times[i]+=end-begin
    if mode!='cpu-only':
        expected=profile(mode,choices)
        for i in range(2):
            require(expected[f'mask{i}_us']==times[i] and expected[f'mask{i}_slots']==slots[i])
    digest=sha(json.dumps(changed,separators=(',',':')).encode())
    return dict(period=period,edges=len(points),initial_ps='' if mode=='cpu-only' else init,
        transitions=len(changed),ties=boundary,sha256=digest,shared_edges=contact,
        direct_swaps=together,uninterrupted=contact-together,
        first240=sum(t<=240 for t in points),first1000=sum(t<=1000 for t in points))

def verify(cases,decisions):
    att=indexed(load('44C/quality.csv'),'case')
    require(set(att)==set(cases))
    traces=[];parts={}
    for name,x in cases.items():
        z=att[name];mode=x['mode']
        local=schedule(mode,{u['k']:u['choice'] for u in decisions.get(name,[])})
        require(all(z[k]=='1' for k in ('native_dram','transport','tile_credit','video_raster','slots_exact')),name)
        require(z['segments']==x['segments']=='400' and z['joint_pass']==x['quality_pass'])
        for k,d in [('period_cycles','period'),('edges','edges'),('transitions','transitions'),
             ('first_slot_offset_ps','initial_ps'),('switch_slot_ties','ties'),('transition_sha256','sha256')]:
            src=x if k=='period_cycles' else z
            require(str(local[d])==src[k],name,k,local[d],src[k])
        parts[x['input'],mode]=local
        traces.append(dict(condition=x['input'],mode=mode,case=name,**local))
    for r in load('44C/prefix.csv'):
        a,b=(parts[r['input'],r[k]] for k in ('reference','candidate'))
        t=r['through_us']
        if t=='40000':
            require(a['sha256']==b['sha256']==r['sha256'])
        else:
            require(a['first'+t]==b['first'+t]==int(r['gate_rows']),r)
    require(len(traces)==280)
    emit('44C/开关时刻和同拍机会.csv',traces)
    print('Gate proof: independently rebuilt',sum(r['transitions'] for r in traces),
          'transitions,',sum(r['ties'] for r in traces),'exact-tick slots across',len(traces),'cases')
    return traces

def test():
    sample={k:schedule(k,{j:'a' for j in range(int(k=='bank'),40)} if k in DYNAMIC else {}) for k in MODES}
    for m,t in sample.items():
        require(t['edges']==(401 if m not in TAGGED else 721 if m=='probe' else 3441 if m in PROBES else 4001),
                m,t)
    require(sample['bank']==sample['alt'] and sample['neutral']==sample['active'])
    require(sample['alt']['transitions']==4000 and sample['probe']['transitions']==160)
    require(sample['active']['uninterrupted']==sample['active']['direct_swaps']==20)
    require(sample['active']['transitions']==3140)
    for alt in (0,1):
        t=schedule('active',{j:str((alt+j)%2) for j in range(40)})
        require(t['uninterrupted']==40*alt and t['direct_swaps']==40*(1-alt))
        require(t['transitions']==3160-40*alt)
    require(sample['fixed24']['initial_ps']==16000 and sample['fixed40']['initial_ps']==40000)
    require(sample['cpu-only']['initial_ps']=='')
    require(sample['bank']['first1000']==101 and sample['probe']['first240']==11)
    print('Gate schedule tests passed, including both mask handovers at 240 us and exact matches.')
if __name__=='__main__':test()
