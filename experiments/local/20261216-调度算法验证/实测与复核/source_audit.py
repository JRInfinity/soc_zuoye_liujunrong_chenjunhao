"""Cross-check actual half-open grant clocks, credit accounting and device identification."""
from checks import *
from sources import sign
from fractions import Fraction
from statistics import median
from re import fullmatch

def tick(t):
    return ((-50000-1000*t)%24)*1000

def count_slots(start,duration):
    return len(range(tick(start),duration*1000000,24000))

def native_conservation(rows,src):
    require(set(indexed(rows,'case'))==set(src))
    for x in rows:
        k=x['case'];q=src[k]
        require(int(x['native_memory_segments'])==int(x['intervals_checked'])==100,k)
        require(all(x[f]=='1' for f in ('grant_retry_inflight','mem_queue_continuity','tile_boundary')))
        require(all(q[f]==x[f] for f in ('slots','grants','natural_idle','gate_idle','isp_due','display_due')))
        require(int(x['grants'])==sum(int(x[f+'_requests']) for f in ('npu0','npu1','isp','display')))
        for j in (0,1):
            u='npu'+str(j)
            require(int(x[u+'_requests'])==20*int(q[u+'_tiles'])+int(x[u+'_unfinished_delta']),k,j)

def transfers(stage):
    table=group(load(stage+'/service.csv'),'input','t','arm')
    mem=indexed(load(stage+'/memory_checks.csv'),'input','t','arm')
    dose=indexed(load(stage+'/dose.csv'),'input','t','arm')
    require(table.keys()==dose.keys()==mem.keys())
    window=[]
    for key,values in table.items():
        name,s,arm=key
        c=mem[key];z=dose[key]
        require(all(c[f]=='1' for f in ('pending_matches','bank_source_matches','conflict_evictions_match')))
        require(int(c['native_segments'])==100)
        require(int(z['slots'])==count_slots(int(s)+10,100),key,z['slots'])
        counts={}
        for rw,field in [('R','rd_bursts'),('W','wr_bursts')]:
            counts[field]=sum(int(r['total']) for r in values if r['rw']==rw)
            require(counts[field]==int(c[field]))
        def nb(src):return sum(int(r['total']) for r in values if r['src']==src)
        window.append(dict(input=name,t=int(s),arm=arm,slots=int(z['slots']),
            new_npu=int(z['n0'])+int(z['n1']),npu0_scheduled=nb('n0'),npu1_scheduled=nb('n1'),
            c0_scheduled=nb('c0'),c2_scheduled=nb('c2'),**counts,scheduled=sum(counts.values())))
    emit(stage+'/发出与内存服务窗口.csv',window)
    return window

def signed_test(paired):
    by_key=indexed(paired,'input','cpu','t','w')
    tests=[]
    for (i,c),rows in group(paired,'input','cpu').items():
        times=sorted(set(int(r['t']) for r in rows))
        for j,t in enumerate(times):
            for w,policy in it.product(('20','50'),('borrow','no_borrow')):
                begin=by_key[i,c,str(t),w]
                end=by_key[i,c,str(t),'100']
                arms=('r0','r1') if policy=='borrow' else ('b0','b1')
                def direction(y,x=None):
                    def count(k):return int(y[k])-(int(x[k]) if x is not None else 0)
                    denom=count('u')
                    if not denom:return 'na'
                    return sign(Fraction(count(arms[0])-count(arms[1]),denom))
                early=direction(begin)
                targets=[('disjoint_remainder',0,direction(end,begin))]
                if j+1<len(times):
                    later=times[j+1]
                    targets.append(('next_onset',int(later-t<100),direction(by_key[i,c,str(later),'100'])))
                for method,overlap,late in targets:
                    a,b=(v in ('0','1') for v in (early,late))
                    ok='na' not in (early,late)
                    tests.append(dict(input=i,cpu=c,t=t,comparison=method,policy=policy,w=w,effective100_overlap=str(overlap),
                           pred=early,observed=late,unavailable=int(not ok),correct=int(ok and early==late),
                           pred_directional=int(a),actual_directional=int(b),both_directional=int(a and b),
                           correct_directional=int(a and b and early==late)))
    key=('comparison','policy','w','effective100_overlap')
    pc=indexed(load('44A/prediction_summary.csv'),*key)
    seen=group(tests,*key)
    require(pc.keys()==seen.keys())
    for k,data in seen.items():
        require(len(data)==int(pc[k]['total']))
        for f in ('unavailable','correct','pred_directional','actual_directional','both_directional','correct_directional'):
            require(sum(z[f] for z in data)==int(pc[k][f]),k,f)
    emit('44A/短窗与下个时点的原机分类复核.csv',tests)
    return tests

def verify_a():
    atoms=indexed(load('44A/summary.csv'),'case')
    cases=indexed([x for x in load('44A/attempts.csv') if x['accepted']=='1'],'case')
    reused=indexed(load('44A/reuse.csv'),'case')
    prior=indexed([x for x in load('43B/attempts.csv') if x['selected']=='1'],'case')
    prior_summary=indexed(load('43B/summary.csv'),'case')
    require(len(atoms)==124 and len(cases)==96 and set(cases).isdisjoint(reused) and
            set(atoms)==set(cases)|set(reused) and set(reused)==set(prior)==set(prior_summary))
    for k,q in reused.items():
        v=prior[k]
        require(q['path'].endswith('/'+v['path']) and q['exit']==v['exit']=='0')
        for f in ('attempt','stats_bytes','stats_sha256','command_sha256'):require(q[f]==v[f],k,f)
        for field in ('npu0_tiles','npu1_tiles','slots','grants','low_mask','low_slices','isp_loss','display_loss'):
            require(atoms[k][field]==prior_summary[k][field],k,field)
    for k,q in atoms.items():
        b=atoms[q['base_case']]
        require(b['arm']=='u' and q['input']==b['input'])
        for j in range(4):require(q[f'base_cpu{j}_inst']==b[f'cpu{j}_inst'])
    native_conservation(load('44A/conservation.csv'),atoms)
    clock=indexed(load('44A/prefix.csv'),'case')
    require(clock.keys()==cases.keys())
    proof=[]
    for k,e in clock.items():
        q=atoms[k];t=int(e['t'])
        require(e['input']==q['input'] and e['t']==q['t'] and e['arm']==q['arm'])
        a,b=[atoms[e[f+'_case']] for f in ('a','b01')]
        require(a['arm']=='a' and b['arm']=='b01' and a['input']==b['input']==q['input'] and b['t']==q['t'])
        require(e['diff_a']==e['diff_b01']==e['paused_new']=='0' and e['prefix_match']=='1')
        require(int(e['prefix_shots'])>=int(e['prefix_hard'])>0 and int(e['compared_fields'])>0)
        require(fullmatch('[a-f0-9]{64}',e['prefix_sha256']))
        require(tick(t)==int(e['onset_slot_offset_ps']) and tick(t+110)==int(e['release_slot_offset_ps']))
        require(int(e['blocked'])==int(e['forced_idle'])+int(e['replaced']))
        require(int(e['forced_idle'])==int(q['gate_idle']))
        require(int(e['active_new'])+int(e['forced_idle'])+int(e['natural_idle'])<=count_slots(t,110))
        proof.append(dict(case=k,input=q['input'],arm=q['arm'],t=t,slots_110=count_slots(t,110),
                slots_100=count_slots(t+10,100),onset_ps=tick(t),release_ps=tick(t+110),
                first_10_slots=count_slots(t,10),prefix_matches=1,paused_new=0,residual_at_10=int(e['residual'])))
        require(proof[-1]['slots_110']==proof[-1]['slots_100']+proof[-1]['first_10_slots'])
    emit('44A/逐条前缀和开关边界.csv',proof)
    doses=transfers('44A')
    tests=signed_test(load('44A/paired.csv'))
    substitute=indexed(load('44A/substitution.csv'),'input','t','paused')
    local=indexed(load(OUT/'44A/实际补位与正常流量差.csv'),'input','t','suspended')
    require(substitute.keys()==local.keys())
    for key,z in substitute.items():
        for remote,observed in [('a_peer','normal_peer'),('borrow_vs_a','peer_delta_vs_A'),('borrow_minus_no_borrow','peer_delta_vs_no'),
               ('total_npu_a','normal_grants'),('total_npu_no_borrow','no_borrow'),('total_npu_borrow','allow_borrow'),
               ('replaced','borrowed_slots'),('forced_idle_no_borrow','forced_no'),('forced_idle_borrow','forced_allow')]:
            require(z[remote]==local[key][observed],key,remote)
    print('44A: actual old receipts',len(reused),'new starts',len(proof),'scheduled windows',len(doses),
          'signed tests',len(tests),'total bursts',sum(r['scheduled'] for r in doses))
    return proof,doses,tests
if __name__=='__main__':verify_a()
