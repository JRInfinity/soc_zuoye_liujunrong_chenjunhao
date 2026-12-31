"""Second-pass factual checks for 4.4C. Connect physical input, per-window decisions, and completed work."""
from checks import *
from directed import INPUTS,MODES,DYNAMIC,FIXED,TAGGED,raw_fields,decide
from statistics import mean
import re

F='44C/'
def raw(k):return load(F+k+'.csv')
def all_parts():
    rawparts=load(HERE/'inputs/44Cparts.csv')
    proofs=group(rawparts,'table')
    earlier=indexed(load(HERE/'inputs/44Cfirstparts.csv'),'file')
    recovered=set()
    total=0
    for table,parts in proofs.items():
        with (IN/'44C'/(table+'.csv')).open(encoding='utf-8-sig',newline='') as stream:
            data=list(csv.reader(stream,strict=True))
        start=1
        for n,r in enumerate(parts,1):
            end=int(r['last_row'])
            require(int(r['part'])==n and int(r['first_row'])==start and start<=end<len(data),table,n)
            require(r['file']==f'{table}-part{n:02d}.csv')
            buf=io.StringIO(newline='')
            csv.writer(buf,lineterminator='\n').writerows([data[0],*data[start:end+1]])
            b=buf.getvalue().encode()
            require(len(b)==int(r['bytes']) and sha(b)==r['sha256'],r['file'])
            if r['file'] in earlier:
                e=earlier[r['file']]
                require(r['sha256']==e['sha256'] and end-start+1==int(e['data_rows_received']))
                recovered.add(r['file'])
            start=end+1
        require(start==len(data))
        total+=start-1
    fp=canonical('44C/csv_fingerprints.csv')
    require(fp[2]==(HERE/'inputs/44Cfingerprint.txt').read_text(encoding='utf8').strip())
    require(len(proofs)==fp[0]==20 and total==3790 and len(rawparts)==83 and recovered==set(earlier))
    print('All 83 parts including the 53 earlier ones and the 20-file digest matched.')

def early_export(folder):
    # The producer returned part byte lengths and digests before the last 4.4C launches finished.
    proof=load(HERE/'inputs/44Cfirstparts.csv')
    require(len(proof)==53)
    groups=defaultdict(list)
    for r in proof:
        table,num=r['file'].removesuffix('.csv').rsplit('-part',1)
        require(int(num)==len(groups[table])+1)
        groups[table].append(r)
    require(len(groups)==8)
    n=0
    for k,rows in groups.items():
        with (folder/(k+'.csv')).open(encoding='utf-8-sig',newline='') as f:
            allrows=list(csv.reader(f,strict=True))
        header=allrows[0]
        cursor=1
        for r in rows:
            take=int(r['data_rows_received'])
            part=allrows[cursor:cursor+take]
            require(take>0 and len(part)==take,r['file'])
            output=io.StringIO(newline='')
            writer=csv.writer(output,lineterminator='\n')
            writer.writerow(header)
            writer.writerows(part)
            b=output.getvalue().encode()
            require(len(b)==int(r['bytes']) and sha(b)==r['sha256'],r['file'],len(b),r['bytes'])
            cursor+=take;n+=take
    print('Early 4.4C export matched all',len(proof),'part hashes,',n,'rows across',len(groups),'tables')
def asint(s):return int(s,0)
def digest(h):return bool(re.fullmatch('[a-f0-9]{64}',h))

def links(allcases):
    starts=indexed([z for z in raw('attempts') if z['accepted']=='1'],'case')
    for case,r in allcases.items():
        z=starts[case]
        require(z['exit']=='0' and z['path'].endswith(r['run']))
        expect=case.removesuffix('-'+r['mode'])+'-cpu-only'
        require(expect==r['base_case'] and r['base_run']==allcases[expect]['run'])
        require(int(r['period_cycles'])==(int(r['mode'][5:]) if r['mode'] in FIXED else 24),r['case'])
        require(int(r['low_target'])==int(10*int(r['low_slices'])<=400))
    aliases=indexed(raw('negative'),'case','axis')
    expected={}
    for name,(s,h,d) in INPUTS.items():
        k=name+'-cpu-only'
        if h==90:expected[k,'Hz']=s+'75'+d+'-cpu-only'
        if d.endswith('s'):expected[k,'page_owner']=name[:-1]+'n-cpu-only'
    require(aliases.keys()==expected.keys() and len(aliases)==18)
    for k,row in aliases.items():
        b=expected[k]
        require(row['reference']==b and row['match']=='1' and row['segments']=='400')
        for i,attr in it.product(range(4),('inst','cycles')):
            f='cpu%d_%s'%(i,attr)
            require(row[f]=='0' and allcases[k[0]][f]==allcases[b][f])
    regress=raw('regression')
    require(len(regress)==2 and sorted(int(r['segments']) for r in regress)==[100,400])
    for r in regress:
        require(r['native_match']=='1' and int(r['divergences'])==0)
        require(set('tick cpu npu stream source bank evict memory_header gate'.split())<=set(r['fields'].split('|')))
        orient='44B' if r['segments']=='100' else '43C'
        previous='HDs-a' if orient=='44B' else 'cA75-fixed24'
        witness=next(y for y in load(orient+'/summary.csv') if y['case']==previous)
        require(r['reference'].endswith(witness['run']))
    return starts

def layouts_checked(allcases):
    probe={}
    for row in raw('seed_fingerprints'):
        for program in row['probe_program']:
            probe[row['seed'],program]=row
    known=indexed(load('44B/layouts.csv'),'layout')
    layout=indexed(raw('layout_fingerprints'),'input')
    require(layout.keys()==INPUTS.keys())
    checked=[]
    for name,r in layout.items():
        s,h,d=INPUTS[name]
        require(r['addr']==d and r['cached']=='1' and r['run']==allcases[name+'-cpu-only']['run'])
        require(r['cpu2_sha256']==probe[s,'O']['main_sha256'])
        require(r['cpu0_sha256']==probe[s,d[0]]['main_sha256'])
        require(r['same_cpu0_cpu2']==str(int(d=='O')) and digest(r['resident_sha256']))
        require(asint(r['cpu_va'])==(0x11200 if d=='O' else 0x60000000))
        if d!='O':
            before=known[d]
            require(int(r['mapped_pages'])==1024 and r['cpu0_pages_sha256']==before['cpu0_map_sha256'])
            require(all(asint(r[f'first{i}'])==asint(before[f'pa{i}']) for i in (0,1)),name)
        else:require(int(r['mapped_pages'])==0)
        checked.append(dict(input=name,seed=s,hz=h,placement=d,
            cpu0_program=r['cpu0_sha256'],cpu2_program=r['cpu2_sha256'],
            order=probe[s,d[0]]['observed_chain_sha256'],mapped_pages=r['mapped_pages'],
            n0_first_pa=hex(asint(r['first0'])),n1_first_pa=hex(asint(r['first1'])),
            resident_sha256=r['resident_sha256'],cpu_map=r['cpu0_pages_sha256']))
    for d,rows in group(checked,'placement').items():
        require(len(rows)==4)
        for field in ('resident_sha256','cpu_map','n0_first_pa','n1_first_pa'):
            require(len({r[field] for r in rows})==1,d,field)
    for seed,rows in group(checked,'seed').items():require(len({r['order'] for r in rows})==1)
    emit(F+'程序与物理布局逐输入核对.csv',checked)
    return checked

def prefix_equivalence(agreed):
    entries=raw('prefix')
    common=indexed([row for row in entries if row['contrast']!='identical-schedule'],'input','contrast')
    samples={'bank-initial':('bank','alt',1000),'active-neutral-initial':('active','neutral',240),
             'active-probe-initial':('active','probe',240)}
    require(set(common)==set(it.product(INPUTS,samples)))
    for (name,group_id),r in common.items():
        require((r['candidate'],r['reference'],int(r['through_us']))==samples[group_id])
        require(int(r['gate_rows'])>=int(r['coarse_rows'])==int(r['through_us'])//100+1)
        require(digest(r['sha256']) and r['match']=='1')
    for name in INPUTS:
        require(common[name,'active-neutral-initial']['sha256']==common[name,'active-probe-initial']['sha256'])
    observed={}
    for r in entries:
        if r['contrast']!='identical-schedule':continue
        require(int(r['through_us'])==40000 and int(r['coarse_rows'])==401 and r['match']=='1')
        pair=(r['input'],)+tuple(sorted((r['candidate'],r['reference'])))
        require(pair not in observed)
        observed[pair]=r
    local=set()
    for x in agreed:
        c=x['condition']
        local.add((c,)+tuple(sorted((x['a'][len(c)+1:],x['b'][len(c)+1:]))))
    require(local==set(observed),'equal schedules',local^set(observed))
    return len(common),len(observed)

def ledger(cases):
    counters=indexed(raw('conservation'),'case')
    exposure=indexed(raw('dose'),'case')
    require(cases.keys()==counters.keys() and len(counters)==280)
    entries=[]
    for case,z in cases.items():
        x=counters[case];pure=z['mode']=='cpu-only'
        require(x['input']==z['input'] and x['baseline']==z['base_case'] and x['mode']==z['mode'])
        require(x['intervals_checked']==x['native_memory_segments']=='400')
        require(all(x[k]=='1' for k in ('tile_boundary','mem_queue_continuity','grant_retry_inflight','config_pair')))
        require(all(x[k]==z[k] for k in ('slots','grants','isp_due','display_due','isp_delivered','display_delivered')))
        requests=[int(x[k+'_requests']) for k in ('npu0','npu1','isp','display')]
        granted=int(x['grants']);blocked=int(x['gate_idle']);natural=int(x['natural_idle'])
        require(sum(requests)==granted and granted+blocked+natural==int(z['slots']))
        if pure:require(case not in exposure and sum(requests)==0)
        else:
            y=exposure[case]
            require(requests[:2]==[int(y['n0']),int(y['n1'])] and sum(requests[2:])==int(y['video']))
            require(y['input']==z['input'] and y['natural']==x['natural_idle'] and y['blocked']==x['gate_idle'])
        row=dict(input=z['input'],mode=z['mode'],case=case,opportunities=int(z['slots']),
            grant=granted,gate_idle=blocked,natural_idle=natural,isp=requests[2],display=requests[3])
        for i in range(2):
            tiles=int(z[f'npu{i}_tiles']);delta=requests[i]-20*tiles
            require(int(x[f'npu{i}_unfinished_delta'])==delta)
            row.update({f'requests{i}':requests[i],f'tiles{i}':tiles,f'boundary_delta{i}':delta})
        entries.append(row)
    emit(F+'获准请求与未完成分块核对.csv',entries)
    return entries

def validate_probes(cases,decisions):
    probes=indexed(raw('probe_diagnostics'),'case')
    require(set(probes)=={k for k,v in cases.items() if v['mode'] in ('active','neutral','probe')})
    compact=[]
    for k,r in probes.items():
        row=cases[k]
        act=row['mode']=='active'
        require(int(r['mask0'])==int(r['mask1'])==40 and int(r['windows_verified'])==160)
        r0,r1,a,b=[int(r[f]) for f in ('res0','res1','first_residual','second_residual')]
        require(r0+r1==a+b and 0<=min(r0,r1,a,b)<=max(r0,r1,a,b)<=40)
        v=int(r['valid_core_votes'])
        require(0<=v<=160 and sum(int(r[f]) for f in ('vote0','vote1','abstain'))==40)
        crossed=int(r['cross0'])+int(r['cross1'])
        require(crossed<=int(r['cross_windows'])<=2*crossed and crossed<=80)
        if act:
            events=decisions[k]
            require((r0,r1)==tuple(sum(ev[f'res{j}'] for ev in events) for j in (0,1)))
            require(a==sum(ev['res'+str(ev['first'])] for ev in events))
            require(v==sum(4-ev['vote'].count('?') for ev in events))
            for letter,f in [('0','vote0'),('1','vote1'),('a','abstain')]:
                require(int(r[f])==sum(x['choice']==letter for x in events))
        compact.append(dict(case=k,condition=row['input'],series=row['addr'][:2],mode=row['mode'],
           events=40,pauses=80,pre_post=160,residuals=r0+r1,first_pending=a,second_pending=b,
           crosses_any_effective_pair=crossed,crossed_windows=int(r['cross_windows']),valid_core_pairs=v,
           vote0=int(r['vote0']),vote1=int(r['vote1']),abstain=int(r['abstain']),used=int(act)))
    emit(F+'三种主动探测的开销与残留.csv',compact)
    return compact

def initial_sample(cases):
    first=indexed(load(HERE/'inputs/first14.csv'),'mode')
    require(set(first)==set(MODES))
    for mode,early in first.items():
        actual=cases['e75HDn-'+mode]
        for field,x in early.items():
            if field.endswith('_ratio'):eq(float(x),float(actual[field]),tol=1e-14)
            else:require(actual[field]==x,field,mode)
    return len(first)

def bank_evidence(cases):
    out=[]
    for b in raw('bank_votes'):
        case=b['case'];z=cases[case]
        d=z['addr'];t=int(b['k'])
        sources={f:raw_fields(b[f],16) for f in ('c0','c1','c2','c3','n0','n1')}
        if d!='O':
            for j in (0,1):
                bins=sources['n'+str(j)]
                i=j^int(d[-1]=='s')
                require(sum(bins)==bins[i],case,t,j,'wrong NPU bank')
            spans=sources['c0']
            if d.startswith('H'):require(sum(spans)==spans[0],case,t,'wrong CPU 0 bank')
            else:require(sum(spans[8:])==0,case,t,'wrong rank')
        row=dict(condition=z['input'],addr=d,epoch=t,case=case,decision=b['choice'])
        for tag,bins in sources.items():
            total=sum(bins)
            row.update({tag+'_count':total,tag+'_banks':sum(int(x>0) for x in bins),
                  tag+'_largest_share':max(bins)/total if total else ''})
        out.append(row)
    require(len(out)==780)
    emit(F+'投票前的来源覆盖和集中度.csv',out)
    return out

def core_influence(runs,events):
    # A ballot deletion recomputes the present decision only. Never extrapolate a counterfactual timeline.
    split=[]
    for z in runs:
        if z['mode'] not in DYNAMIC:continue
        items=events[z['case']]
        for cpu in range(4):
            n=Counter(ev['vote'][cpu] for ev in items)
            altered=lost=release=0
            for ev in items:
                v=ev['vote']
                before=ev['choice']
                require(decide(v)[0]==before)
                after=decide(v[:cpu]+'?'+v[cpu+1:])[0]
                if before!=after:
                    altered+=1
                    if after=='a':lost+=1
                    elif before=='a':release+=1
            require(altered==lost+release and sum(n.values())==len(items))
            split.append(dict(condition=z['condition'],series=z['series'],mode=z['mode'],cpu=cpu,
                events=len(items),missing=n['?'],below=n['a'],v0=n['0'],v1=n['1'],
                decisive=lost,breaks_conflict=release,same_snapshot_changes=altered))
    summary=[]
    for k,part in group(split,'series','mode','cpu').items():
        result={f:sum(z[f] for z in part) for f in
               ('events','missing','below','v0','v1','decisive','breaks_conflict','same_snapshot_changes')}
        summary.append(dict(series=k[0],mode=k[1],cpu=k[2],cases=len(part),**result))
    require(len(split)==160 and len(summary)==24)
    emit(F+'逐输入每颗核的投票作用.csv',split)
    emit(F+'按地址和策略分核汇总.csv',summary)
    return split,summary

def evaluate(runs,decisions,equivalent):
    early_export(IN/'44C')
    all_parts()
    cases=indexed(raw('summary'),'case')
    starts=links(cases)
    matches=initial_sample(cases)
    placement=layouts_checked(cases)
    n,agree=prefix_equivalence(equivalent)
    ledger_rows=ledger(cases)
    probes=validate_probes(cases,decisions)
    bank=bank_evidence(cases)
    core,bygroup=core_influence(runs,decisions)
    print('Checked 4.4C',len(starts),'receipts,',matches,'initial cases,',n,'initial prefixes,',agree,'shared schedules,',
          len(ledger_rows),'endpoint ledgers,',sum(x['pauses'] for x in probes),'active pauses and',len(bank),'bank inputs')
    return probes,bygroup
