"""Physical placement audit: provenance, access order, real pulses, row service and swap contrasts."""
from checks import *
from fractions import Fraction
from source_audit import transfers, native_conservation, count_slots, tick
from layouts import LAYOUTS,dec
import re

def src(path):
    return load('44B/'+path+'.csv')

def validate_references(cases):
    receipts=indexed([x for x in src('attempts') if x['accepted']=='1'],'case')
    formal={k:v for k,v in receipts.items() if v['kind'] in ('main','baseline')}
    require(cases.keys()==formal.keys() and len(cases)==96)
    for key,z in cases.items():
        b=cases[z['base_case']]
        require(b['input']==z['input']==z['layout'] and b['arm']=='u' and b['run']==z['base_run'])
        require(formal[key]['path'].endswith('/'+z['run']) and formal[key]['attempt']==z['attempt'])
        for j in range(4):
            require(b[f'cpu{j}_inst']==z[f'base_cpu{j}_inst'])
            require(z[f'cpu{j}_cycles']==z[f'base_cpu{j}_cycles']=='10000000')
    mapping=indexed(src('case_map'),'layout','t','arm')
    require(set(mapping)==set(it.product(LAYOUTS,('1500','6500'),('u','a','b0','b1','b01'))))
    for (name,t,arm),r in mapping.items():
        q=cases[r['case']]
        require(q['layout']==name and q['arm']==arm and q['run']==r['run'] and q['attempt']==r['attempt'])
        require(q['t']==('' if arm in ('u','a') else t))
    prior=indexed([x for x in load('43B/attempts.csv') if x['selected']=='1'],'case')
    old=indexed(src('references'),'case')
    for k,x in old.items():
        p=prior[k]
        for tag in ('attempt','stats_bytes','stats_sha256','command_sha256','exit'):
            require(x[tag]==p[tag],k,tag)
        require(x['old_index_matches']=='1' and x['run'].endswith('/'+p['path']))
    regs=indexed(src('regression'),'case')
    require(set(regs)=={'regression-off','regression-contiguous'})
    for k,x in regs.items():
        require(x['result']=='PASS' and x['reference']==old['D-A']['run'] and k in receipts)
        require([int(x[t]) for t in ('coarse','exact','segments','memory')]==[101,290,100,100])
    neg=indexed(src('negative'),'layout')
    require(set(neg)==set(LAYOUTS))
    for name,z in neg.items():
        a=cases[z['case']]
        b=cases[z['base_case']]
        require(a['arm']==b['arm']=='u' and a['input']==name and z['ref_layout']==b['input'])
        require(name[0]==b['input'][0] and z['passed']=='1')
        require([int(z[f]) for f in ('segments','cores','fields_per_core','diff_fields','max_inst_diff',
                                     'max_cycles_diff','max_other_diff')]==[100,4,8,0,0,0,0])
        for i in range(4):
            require(a[f'cpu{i}_inst']==b[f'cpu{i}_inst'])
    return receipts

def validate_design(receipts,permutations):
    tables=group(src('functional'),'probe')
    rings=indexed(tables['full_output_ring'],'layout','npu')
    require(set(rings)==set(it.product(LAYOUTS,'01')))
    for (name,n),row in rings.items():
        require(row['case'] in receipts and row['coverage']=='64' and row['decoded_pages']=='17' and row['result']=='PASS')
        require(int(row['cmd_entries'])>=64*16 and int(row['workbegin'])<25000000000)
        require(re.fullmatch('[a-f0-9]{64}',row['raw_sha256']))
    for n in '01':require(len({rings[name,n]['raw_sha256'] for name in LAYOUTS})==1)
    chain=tables['actual_chain']
    expect=indexed(permutations,'seed')['orig']
    require({z['layout'][0] for z in chain}==set('SH') and len(chain)==2)
    for row in chain:
        require(row['case'] in receipts and row['result']=='PASS' and row['coverage']=='65536')
        require(int(row['workbegin'])<25000000000 and row['raw_sha256']==expect['full_sha256'])
        require(row['first_256_sha256']==expect['prefix_sha256'])
    meta=src('layouts')
    require(len({z['other_sha256'] for z in meta})==1)
    mapping=indexed(src('cpu_pages'),'cpu_layout','idx')
    for idx in map(str,range(1024)):
        s,h=(mapping[name,idx] for name in 'SH')
        require(s['va']==h['va'] and int(s['va'],0)==0x60000000+int(idx)*4096)
        for x in (s,h):
            require(dec(int(x['pa'],0))==tuple(int(x[k]) for k in ('rank','bank','row','offset')))
        require(all(s[f]==h[f] for f in ('rank','row','offset')))
    for name,items in group(src('sources'),'layout').items():
        indexed(items,'requestor_id')
        lookup=indexed(items,'requestor')
        for i in range(4):
            require(lookup['cpu%d.data'%i]['src']=='c'+str(i))
        require(lookup['writebacks']['src']=='wb')
        for f,n in [('npu0','n0'),('npu1','n1'),('stream0','isp'),('stream1','display')]:
            require(lookup[f]['src']==n)
    bank=group(src('bank_map'),'layout','src')
    for d in LAYOUTS:
        for tag in ('c0','c2','n0','n1'):
            records=bank[d,tag]
            bins={(int(r['rank']),int(r['bank'])) for r in records if int(r['total'])}
            if tag=='c0':
                require(bins==({(0,0)} if d[0]=='H' else {(0,i) for i in range(8)}))
            elif tag=='c2':require(len(bins)>1)
            else:
                q=(tag=='n1')^(d[2]=='s')
                require(bins=={(0,int(q and d[1]=='D'))},d,tag)

def pulse_limits(cases):
    rows=src('prefix')
    windows=indexed(src('dose'),'input','t','arm')
    require({k for k,z in cases.items() if z['arm'].startswith('b')}==set(indexed(rows,'case')))
    require(len(rows)==72 and len(windows)==96)
    for k,part in group(rows,'layout','t').items():
        require(len(part)==3 and len({z['prefix_sha256'] for z in part})==1)
    info=[]
    for e in rows:
        k=e['case'];z=cases[k]
        name=e['layout'];s=e['t'];t=int(s);arm=e['arm']
        a=cases[e['a_case']]
        require(a['arm']=='a' and name==a['layout']==z['layout'] and e['a_run']==a['run'])
        require(s==z['t'] and arm==z['arm'] and e['diff_a']=='0' and e['prefix_match']=='1')
        require(int(e['prefix_shots'])>=int(e['prefix_hard'])>0 and int(e['prefix_coarse'])==t//100)
        require(tick(t)==int(e['onset_slot_offset_ps']) and tick(t+110)==int(e['release_slot_offset_ps']))
        require(int(e['slots'])==count_slots(t,110)==count_slots(t,10)+count_slots(t+10,100))
        require(int(e['blocked'])==int(e['forced_idle'])==int(z['gate_idle'])>0 and e['replaced']=='0')
        w=windows[name,s,arm]
        require(int(w['slots'])==count_slots(t+10,100))
        require(w['replaced']=='0' and int(w['blocked'])==int(w['forced_idle'])<=int(e['forced_idle']))
        require(sum(int(w[f]) for f in ('n0','n1','video','forced_idle','natural_idle'))==int(w['slots']))
        require(sum(int(e[f]) for f in ('n0','n1','forced_idle','natural_idle'))<=int(e['slots']))
        held=[]
        for j in '01':
            if j not in arm:continue
            require(e['n'+j]==w['n'+j]=='0')
            held.append(int(e['npu'+j+'_drain_ps']))
        require(min(held)>=0 and max(held)<=110000000)
        require(e['residual']==w['residual']==str(int(max(held)>10000000)),k)
        info.append(dict(case=k,layout=name,t=t,arm=arm,shots=int(e['prefix_shots']),common_prefix=e['prefix_sha256'],
                onset_ps=tick(t),release_ps=tick(t+110),slots_110=count_slots(t,110),slots_100=count_slots(t+10,100),
                forced_110=int(e['forced_idle']),forced_100=int(w['forced_idle']),held_sources=len(held),
                residual_at_10=int(w['residual']),residual_sources=sum(p>10000000 for p in held),
                max_drain_us=max(held)/1e6,remaining_until_clear_us=max(0,max(held)-10000000)/1e6))
    emit('44B/开关边界与在途残留.csv',info)
    return info

def signed_proof(values,swaps):
    local=indexed(swaps,'condition','t','cpu')
    remote=indexed(src('swaps'),'pair','t','cpu')
    require(len(remote)==len(local)==48)
    V=indexed(values,'layout','t','cpu')
    R=[]
    W=indexed(src('dose'),'input','t','arm')
    for (pair,t,c),x in local.items():
        m=remote[pair,str(t),str(c)]
        a,b=x['Xn'],x['Xs']
        for placement,expected in (('n',a),('s',b)):
            q=V[pair+placement,t,c]
            require(m['layout_'+placement]==pair+placement)
            require(int(m['u'])==q['u'] and int(m['x_'+placement+'_num'])==q['b0']-q['b1'])
            eq(m['x_'+placement],expected)
        eq(m['difference_x_s_minus_n'],b-a)
        require(int(m['sign_flip'])==int(a*b<0))
        require(int(m['flip_gt_one_pp'])==int(a*b<0 and min(abs(a),abs(b))>Fraction(1,100)))
        for placement in 'ns':
            name=pair+placement
            u=V[name,t,c]
            d0,d1=[W[name,str(t),arm] for arm in ('b0','b1')]
            g0,g1=int(d0['n1']),int(d1['n0'])
            R.append(dict(layout=name,t=t,cpu=c,u=u['u'],a=u['a'],b0=u['b0'],b1=u['b1'],
                x_pp=float(100*u['X']),G0_pp=float(100*u['G0']),G1_pp=float(100*u['G1']),
                page_pp=float(100*x['page']),device_pp=float(100*x['device']),
                Xn_pp=float(100*a),Xs_pp=float(100*b),
                at0=x['class0'],at1=x['class1'],at2=x['class2'],
                npu_grants_under_b0=g0,npu_grants_under_b1=g1,grant_delta=g0-g1,
                grant_delta_pct=100*(g0-g1)/g1,close=int(100*abs(g0-g1)<=g1),
                residual_b0=int(d0['residual']),residual_b1=int(d1['residual'])))
    emit('44B/交换方向与单停授权.csv',R)
    return R

def service_outcome(values):
    raw=indexed(src('service'),'input','t','arm','src','rw')
    R=[]
    for v in values:
        d=v['layout'];t=v['t'];c=v['cpu']
        if c not in (0,2):continue
        normal=raw[d,str(t),'a','c'+str(c),'R']
        for arm in ('a','b0','b1','b01'):
            s=raw[d,str(t),arm,'c'+str(c),'R']
            n=int(s['total'])
            require(n>0 and n==sum(int(s[q]) for q in ('hit','closed','conflict')))
            def measure(z,f,factor):
                return factor*int(z[f])/int(z['total'])
            row=dict(layout=d,t=t,cpu=c,arm=arm,submitted=v[arm],change_vs_a=v[arm]-v['a'],
                     recovery_pp=100*(v[arm]-v['a'])/v['u'],data_reads=n,hit=int(s['hit']),closed=int(s['closed']),
                     conflict=int(s['conflict']),conflict_change=int(s['conflict'])-int(normal['conflict']))
            for key,tag,scale in (('conflict','conflicts_per_1k',1000),('wait_select_ps','queue_ns',.001),
                                  ('wait_cmd_ps','command_ns',.001)):
                result=measure(s,key,scale)
                row[tag]=result;row[tag+'_change']=result-measure(normal,key,scale)
            R.append(row)
    require(len(R)==192)
    emit('44B/指针核实际提交与内存排队.csv',R)
    return R

def evaluate(permutations,values,swaps):
    cases=indexed(src('summary'),'case')
    receipts=validate_references(cases)
    validate_design(receipts,permutations)
    native_conservation(src('conservation'),cases)
    log=transfers('44B')
    proof=pulse_limits(cases)
    effects=signed_proof(values,swaps)
    rates=service_outcome(values)
    print('44B: locations, controls, ring, node order and case ledgers checked',
          'service windows',len(log),'scheduled bursts',sum(x['scheduled'] for x in log),
          'residual',sum(x['residual_at_10'] for x in proof),'of',len(proof))
    return proof,effects,rates
