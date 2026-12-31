"""Read only the archived CSV files. No gem5 run or counterfactual simulation."""
from pathlib import Path
from collections import defaultdict, Counter
import csv, hashlib
ROOT=Path(__file__).resolve().parent
OLD=ROOT.parent/'20261214-四阶段实验'
sha={p:h for h,p in (s.split('  ',1) for s in (OLD/'SHA256SUMS.txt').read_text('utf-8').splitlines())}
def read(name):
    rel='data/'+name+'.csv'
    f=OLD/rel
    assert hashlib.sha256(f.read_bytes()).hexdigest()==sha[rel]
    with f.open(encoding='utf-8-sig',newline='') as s:return list(csv.DictReader(s))
def save(name,rows):
    with (ROOT/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
if not __debug__:raise RuntimeError('Use python without -O')
wait={r['case']:r for r in read('dram_wait_ipc') if r['group']=='unseen'}
mask={r['case']:r['low_mask'] for r in read('dram_thresholds') if r['stage']=='4A'}
steps=defaultdict(list)
for r in read('s4a_steps'):
    if r['case'] in wait:steps[r['case']].append(r)
assert len(steps)==len(wait)==24
rows=[]
for case,seq in sorted(steps.items()):
    w=wait[case]
    low=[int(c,16)!=0 for c in mask[case]]
    assert len(seq)==len(low)==340
    hist=Counter()
    for i,s in enumerate(seq):
        assert int(s['slice'])==i+1
        high=s['flag']=='U'
        hist['segments']+=1
        hist['any_low']+=low[i]
        hist['high_wait']+=high
        hist['high_and_low']+=high and low[i]
        hist['high_only']+=high and not low[i]
        hist['low_only']+=not high and low[i]
        if i+1==len(seq):
            assert s['applied_delta']==''
            hist['last_high']+=high
            continue
        delta=int(seq[i+1]['period'])-int(s['period'])
        assert delta==int(s['applied_delta']) and delta in (-4,0,4)
        assert int(s['request'])==int(seq[i+1]['period'])
        if high:
            repeated=i>0 and seq[i-1]['flag']=='U'
            needs_up=w['mode']=='confirm1' or repeated
            cap={75:68,90:56}[int(w['fps'])]
            assert delta==(4 if needs_up and int(s['period'])<cap else 0)
            hist['held_high']+=not needs_up
            hist['capped_high']+=needs_up and delta==0
        if delta>0:
            assert high
            hist['applied_up']+=1
            hist['up_with_any_low']+=low[i]
    for key in ['segments','any_low','high_wait','high_and_low','high_only','low_only','applied_up','up_with_any_low']:
        assert hist[key]==int(w[key]),(case,key)
    assert hist['high_wait']==sum(hist[k] for k in ['last_high','held_high','capped_high','applied_up'])
    rows.append(dict(case=case,mode=w['mode'],**{k:hist[k] for k in 'segments high_wait any_low high_and_low high_only low_only last_high held_high capped_high applied_up up_with_any_low'.split()}))
for mode in ('confirm1','confirm2'):
    subset=[r for r in rows if r['mode']==mode]
    assert len(subset)==12
    print(mode,{k:sum(r[k] for r in subset) for k in rows[0] if k not in ('mode','case')})
save('逐条件反馈核对.csv',rows)
groups=defaultdict(dict)
for r in read('s4s_all_modes'):
    if r['group']!='unseen':continue
    key=(r['fps'],r['policy'],r['seed_index'])
    assert r['mode'] not in groups[key] and r['passes']=='1'
    groups[key][r['mode']]=r
assert len(groups)==12
pairs=[]
for (fps,pol,seed),v in sorted(groups.items()):
    assert len(v)==4
    c,b=v['confirm2'],v['fixed36']
    tiles=int(c['tiles'])-int(b['tiles'])
    gap=round(float(c['max_gap_us'])-float(b['max_gap_us']),6)
    ipc=100*(float(c['min_ipc'])-float(b['min_ipc']))
    lows=int(c['low_slices'])-int(b['low_slices'])
    dominates=tiles<0 and gap>=0 and ipc<=0 and lows>=0
    pairs.append(dict(fps=fps,policy=pol,seed=seed,C2=c['case'],fixed36=b['case'],tiles_delta=tiles,
                      max_gap_delta_us=gap,min_ipc_delta_pp=round(ipc,6),low_slices_delta=lows,
                      fixed36_dominates=int(dominates)))
save('双段确认减固定36.csv',pairs)
for fps in ('75','90'):
    a=[r for r in pairs if r['fps']==fps]
    print(fps, 'C2 more tiles',sum(r['tiles_delta']>0 for r in a),'/',len(a),
          'fixed36 dominates',sum(r['fixed36_dominates'] for r in a))
print('max wait ratio in four reference traces:',max(float(r['peak_wait_ratio']) for r in read('dram_steps')))
