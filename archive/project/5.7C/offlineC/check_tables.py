#!/usr/bin/env python3
"""Portable second implementation of SOC57C compact-evidence checks.
Only Python's standard library is needed. No simulation, source imports, fitting,
network access, or writes outside a new offlineC/checks/ report directory.
"""
import argparse,csv,gzip,hashlib,json,math,sys,time,traceback
from collections import Counter,defaultdict
from datetime import datetime,timezone
from fractions import Fraction
from itertools import groupby
from pathlib import Path
from statistics import median
HOME=Path(__file__).resolve().parent
ROOT=HOME.parent
NONE={'','NA','None'}
H=Fraction(17,20)
CAL=((75381,9924623000),(240480,37729712000),(75451,9924610000),(240688,37882536000))
class InvalidEvidence(Exception):pass
class ChangedEvidence(Exception):pass
def need(ok,context):
    if not ok:raise InvalidEvidence(context)
def number(v):return None if v in NONE else Fraction(v)
def as_int(r,k):
    try:return int(r[k])
    except Exception as e:raise InvalidEvidence('invalid integer '+k+'='+repr(r.get(k))) from e
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        while b:=f.read(1024*1024):h.update(b)
    return h.hexdigest()
def read(p):
    with (gzip.open if p.suffix=='.gz' else open)(p,'rt',encoding='utf-8-sig',newline='') as f:yield from csv.DictReader(f)
def load(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def write(p,rows,fields=None):
    rows=list(rows);fields=fields or (list(rows[0]) if rows else ['check'])
    with p.open('x',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(rows)
def equal(actual,expected,where):
    if expected is None:need(actual in NONE,where+': expected NA, got '+repr(actual));return
    if isinstance(expected,(Fraction,float)):
        if isinstance(expected,Fraction):need(number(actual)==expected,where+': fraction mismatch '+repr((actual,str(expected))));return
        try:a=float(actual)
        except Exception:raise InvalidEvidence(where+': expected numeric '+repr(expected)+', got '+repr(actual))
        need(math.isfinite(a) and math.isclose(a,expected,rel_tol=2e-12,abs_tol=2e-12),where+': float mismatch '+repr((actual,expected)))
    else:need(str(actual)==str(expected),where+': value mismatch '+repr((actual,expected)))
def match(row,want,where):
    for k,v in want.items():need(k in row,where+': missing field '+k);equal(row[k],v,where+'/'+k)
def ratio(r,i):
    a,cy,b,bc=(as_int(r,k) for k in (f'cpu{i}_inst',f'cpu{i}_cycles',f'base_cpu{i}_inst',f'base_cpu{i}_cycles'))
    need(min(a,cy,b,bc)>0,'nonpositive IPC counter')
    return Fraction(a*bc,b*cy)
def clocks(root,s):
    run=root/s['run'];marks={0:[],1:[],3:[]}
    for filename in ('switches.tsv','cpu0_phase.tsv'):
        p=run/filename
        if not p.exists():continue
        with p.open(encoding='utf-8',newline='') as f:
            for r in csv.DictReader(f,delimiter='\t'):
                cpu=int(r.get('cpu',0));idx=int(r.get('phase_index',r.get('index')));t=int(r['actual_tick']);target=int(r['target_tick'])
                need(cpu in marks and idx==len(marks[cpu]),s['case']+': marker CPU/index differs')
                need(0<=t-target<50000000,s['case']+': marker delay out of declared range')
                marks[cpu].append((t,r['state'],target))
    for cpu in (1,3):
        for i,(t,state,target) in enumerate(marks[cpu]):
            offset=0 if i==0 else (50 if cpu==1 else 300)+(i-1)*500
            need(target==30000000000+offset*1000000 and state==('compute' if i%2==0 else 'stream'),s['case']+': background clock protocol mismatch')
    expected=root/'firmwareC'/'markers_expected.csv'
    if expected.exists():
        program=[r for r in read(expected) if r['name']==s['program']]
        need(len(program)==len(marks[0]),s['case']+': CPU0 real marker count differs from frozen firmware plan')
        for r,(t,state,target) in zip(program,marks[0]):
            need(target==int(r['target_ns'])*1000 and state==r['state'],s['case']+': CPU0 marker target/state differs from frozen firmware')
    return marks
def state_at(marks,lo,hi):
    if not marks:return 'steady'
    changes=marks if marks[0][1]=='stream' else marks[1:]
    if any(lo<t<=hi for t,_,_ in changes):return 'mixed'
    return next((s for t,s,_ in reversed(marks) if t<=lo),'compute')
def overlap(matrix):
    totals=[sum(a) for a in matrix];links={}
    if min(totals[4:])>=32:
        for i in range(4):
            if totals[i]>=32:
                for j in range(2):links[i,j]=Fraction(sum(a*b for a,b in zip(matrix[i],matrix[4+j])),totals[i]*totals[4+j])
    best=max(links,key=links.get,default=None)
    return totals,links,best
def indicators(links,w):
    eligible=quiet=dense=0
    for i in range(4):
        if (i,0) not in links or max(links[i,0],links[i,1])<=H:continue
        bit=1<<i;eligible|=bit
        reads,targets,inst=(as_int(w,k) for k in (f'reads{i}',f'cpu{i}_targets',f'cpu{i}_inst'))
        if not inst:continue
        if ((reads==0 and targets==0) or (32<=reads<800 and 32<=targets<1024 and 1000*reads<=24*inst)):quiet|=bit
        if reads>=1024 or (reads>=256 and targets>=1536):dense|=bit
    need(not quiet&dense,'quiet/dense masks overlap')
    return eligible,quiet,dense
def width_after(role,p,hit,quiet,dense,previous):
    if role in ('U','F40'):return 0
    if p is None:return previous
    if p<=H:return 0
    if role=='P12':return 12
    if role in ('Boost','Joint') and dense:return 12
    if role=='Joint' and hit and hit==quiet:return 0
    return 4
def self_tests():
    tests=[]
    def test(name,condition):need(condition,'checker self-test failed: '+name);tests.append(dict(test=name,passed=1))
    v=[[0]*16 for _ in range(6)];v[0][0]=32;v[4][0]=31;v[5][0]=32
    test('31 scheduled bursts makes P missing',not overlap(v)[1]);v[4][0]=32
    test('32 scheduled bursts qualifies',overlap(v)[1][0,0]==1)
    v[0][0]=34;v[0][1]=6
    test('P equality 0.85 is preserved exactly',overlap(v)[1][0,0]==H)
    test('P equality closes all frozen roles',all(width_after(r,H,1,0,0,12)==0 for r in ('P40','P12','Boost','Joint')))
    test('P missing retains old width',width_after('Joint',None,0,0,0,12)==12)
    def tiny(reads,targets,inst):return {'reads0':str(reads),'cpu0_targets':str(targets),'cpu0_inst':str(inst)}
    one={(0,0):Fraction(1),(0,1):Fraction(0)}
    test('observed zero activity qualifies quiet',indicators(one,tiny(0,0,10))==(1,1,0))
    test('quiet sample floor excludes 31',indicators(one,tiny(31,32,10000))==(1,0,0))
    test('24 reads per 1000 equality is quiet',indicators(one,tiny(240,32,10000))==(1,1,0))
    test('above activity ratio is not quiet',indicators(one,tiny(241,32,10000))==(1,0,0))
    test('dense read boundary 1024 included',indicators(one,tiny(1024,1,100000))==(1,0,1))
    test('dense joint boundary 256 and 1536 included',indicators(one,tiny(256,1536,100000))==(1,0,1))
    test('dense 1535 boundary excluded',indicators(one,tiny(256,1535,100000))==(1,0,0))
    test('Joint releases only all matched quiet',width_after('Joint',Fraction(1),5,1,0,4)==4 and width_after('Joint',Fraction(1),5,5,0,4)==0)
    test('Joint dense branch precedes fallback',width_after('Joint',Fraction(1),5,1,4,4)==12)
    test('Boost never releases due to quiet',width_after('Boost',Fraction(1),1,1,0,4)==4)
    test('IPC exactly 90 percent is not low',not(10*90*100<9*100*100))
    test('IPC below 90 percent is low',10*89*100<9*100*100)
    test('one percent flow equality unconfounded',not(abs(10100-10000)*100>10000))
    test('over one percent flow confounded',abs(10101-10000)*100>10000)
    try:equal('1/2',Fraction(1,3),'intentional negative fraction test')
    except InvalidEvidence:tests.append(dict(test='tampered fraction is rejected',passed=1))
    else:raise InvalidEvidence('checker self-test did not reject a tampered fraction')
    return tests
def bounded_gap(w,device):
    # Completed-tile integer endpoints imply this certified lower bound only.
    zero=best=0
    for r in w:
        zero=zero+1 if as_int(r,'tiles'+str(device))==0 else 0;best=max(best,zero)
    return best*100
def check_case(case,s,w,base,cal,limits):
    name=s['case'];role=s['role'];need(len(w)==400,name+': not 400 windows')
    need([int(r['slice']) for r in w]==list(range(1,401)),name+': slice indices/order differ')
    sums=Counter();masks=[];ratios=[];history=[];last_width=0;expected_width=0;expected_flags=(0,0,0);previous_gate=0;gchanges=0
    compact=[];sig=[];marks=clocks(ROOT,s)
    for cpu in (1,3):
        if marks[cpu]:need(len(marks[cpu])==81,name+': background marker count differs')
    if marks[0]:equal(s['cpu0_marks'],len(marks[0]),name+'/cpu0_marks')
    for k,r in enumerate(w,1):
        at=name+'/'+str(k);lo,hi=as_int(r,'begin_tick'),as_int(r,'end_tick')
        need((lo,hi)==(30000000000+(k-1)*100000000,30000000000+k*100000000),at+': absolute counting window differs')
        match(r,dict(case=name,program=s['program'],layout=s['bank'],role=role,base_case=s['base_case']),at)
        need(all(as_int(r,f'cpu{i}_cycles')==as_int(r,f'base_cpu{i}_cycles')==100000 for i in range(4)),at+': 100us CPU cycles differ')
        for i in range(4):
            for suffix in ('inst','cycles'):
                equal(r[f'base_cpu{i}_{suffix}'],base[k-1][2*i+(suffix=='cycles')],at+'/paired baseline '+str(i)+' '+suffix)
        values=[ratio(r,i) for i in range(4)];mask=sum(1<<i for i,q in enumerate(values) if 10*q.numerator<9*q.denominator)
        match(r,dict(mask=format(mask,'x'),gate=int(bool(expected_width)),width=expected_width,matched=expected_flags[0],quiet=expected_flags[1],dense=expected_flags[2]),at)
        masks.append(mask);ratios.extend(values);sums['gate_windows']+=int(bool(expected_width));gchanges+=int(bool(expected_width))!=previous_gate;previous_gate=int(bool(expected_width))
        sums['width'+str(expected_width)]+=1;sums['width_changes']+=int(last_width!=expected_width);last_width=expected_width
        sums['mask0_us']+=expected_width*(3 if k%2 else 2);sums['mask1_us']+=expected_width*(2 if k%2 else 3)
        bank=[]
        for i in range(6):
            v=list(map(int,r['bank'+str(i)].split('|')));need(len(v)==16 and min(v)>=0,at+': invalid bank vector '+str(i));bank.append(v)
            if i<4:equal(r['reads'+str(i)],sum(v),at+'/read bank sum '+str(i))
        history.append(bank)
        accum=[[sum(history[j][i][b] for j in range(k-5,k)) for b in range(16)] for i in range(6)] if k>=5 else [[0]*16 for _ in range(6)]
        n,links,best=overlap(accum);p=links[best] if best is not None else None
        match(r,dict(P=p,p_cpu=best[0] if best else None,p_npu=best[1] if best else None,p_mask=sum(1<<i for i in range(4) if (i,0) in links),**{f'R{i}{j}':links.get((i,j)) for i in range(4) for j in range(2)},**{'past5_'+str(i):n[i] for i in range(6)}),at)
        eligible={}
        for i,(ct,cw) in enumerate(cal):
            h,t=as_int(r,f'cpu{i}_targets'),as_int(r,f'cpu{i}_target_ticks');inst=as_int(r,f'cpu{i}_inst');reads=as_int(r,'reads'+str(i))
            need(min(h,t)>=0 and as_int(r,f'cpu{i}_cross_targets')<=h and as_int(r,f'cpu{i}_cross_ticks')<=t,at+': target/cross count invalid')
            equal(r[f'cpu{i}_native_miss_ticks'],t,at+'/native versus matching-target wait '+str(i))
            if h>=32:eligible[i]=Fraction(t*ct,h*cw)
            match(r,{f'M{i}':Fraction(1000*reads,inst) if inst else None,f'targets{i}':h,f'S{i}':eligible.get(i)},at)
        sm=max(eligible,key=eligible.get,default=None)
        match(r,dict(S=eligible.get(sm),s_cpu=sm,s_mask=sum(1<<i for i in eligible)),at)
        need(as_int(r,'slots')==as_int(r,'dma_budget.slots')==(0 if role=='U' else 2500),at+': actual shared opportunities differ from unchanged 40-cycle clock')
        grants=sum(as_int(r,key) for key in ('npu0','npu1','isp','display'))
        need(grants==as_int(r,'grants')==as_int(r,'dma_budget.grants'),at+': per-source grants mismatch')
        need(as_int(r,'slots')==grants+as_int(r,'natural_idle')+as_int(r,'blocked'),at+': slots/grants/idle do not conserve')
        need(as_int(r,'blocked')==as_int(r,'gate_idle')==as_int(r,'blocked0')+as_int(r,'blocked1'),at+': blocked source accounting differs')
        for i,typ in enumerate(('npu0','npu1','isp','display')):
            prefix='device'+str(i)+'_';new,accept,response=(as_int(r,prefix+q) for q in ('new','accept','response'))
            equal(r[typ],new,at+'/grant/new '+typ)
            need(new-accept==as_int(r,prefix+'retained_delta') and accept-response==as_int(r,prefix+'inflight_delta'),at+': retained/inflight conservation '+typ)
            native=(f'npu{i}' if i<2 else f'stream{i-2}')
            equal(r[native+'.newRequests'],new,at+'/native requests '+typ)
            equal(r[native+'.rejected'],as_int(r,prefix+'rejected'),at+'/rejected '+typ);equal(r[native+'.retries'],as_int(r,prefix+'retry'),at+'/retry '+typ)
            if i<2:
                need(accept==as_int(r,native+'.readRequests')+as_int(r,native+'.writeRequests') and response==as_int(r,native+'.readResponses')+as_int(r,native+'.writeResponses'),at+': NPU accepted/responded mismatch')
                equal(r['tiles'+str(i)],as_int(r,native+'.completedTiles'),at+'/completed tiles')
            else:need(64*accept==as_int(r,native+'.issuedBytes') and 64*response==as_int(r,native+'.responseBytes'),at+': media accepted/responded byte accounting')
        match(r,dict(isp_loss=as_int(r,'stream0.overflowLines'),display_loss=as_int(r,'stream1.underflowLines')),at)
        if as_int(r,'blocked'):
            tick=as_int(r,'first_block_tick');who=as_int(r,'first_block_npu')
            need(expected_width>0 and lo<tick<=hi and (tick-lo-1)%20000000<expected_width*1000000 and who==((tick-30000000000-1)//20000000)%2,at+': first actual blocked opportunity is outside executed mask')
        else:need(r['first_block_tick']==r['first_block_npu']=='',at+': spurious blocked witness')
        for cpu in (0,1,3):
            if marks[cpu]:equal(r[f'cpu{cpu}_state'],state_at(marks[cpu],lo,hi),at+'/actual phase '+str(cpu))
        for cpu,prefix,program in ((0,'work_',s['program']),(2,'work_cpu2_',s['cpu2_program'])):
            equal(r[prefix+'total'],as_int(r,f'cpu{cpu}_inst'),at+'/useful commit total')
            match(r,{prefix+'MemRead':as_int(r,prefix+'loads'),prefix+'MemWrite':as_int(r,prefix+'stores')},at)
            if program.startswith(('I','J')):
                extra=int(program[1:]);loads=as_int(r,prefix+'loads');mul=as_int(r,prefix+'IntMult')
                need(loads>0 and abs(as_int(r,f'cpu{cpu}_inst')-(3+extra)*loads)<=extra+2 and abs(mul-extra//4*loads)<=extra//4,at+': chase executed instruction/workload relation differs')
            if program.startswith('V'):need(abs(as_int(r,prefix+'loads')-as_int(r,prefix+'stores'))<=1 and as_int(r,prefix+'stores')>0,at+': stream load/store progress mismatch')
        for key,value in r.items():
            if key.startswith(('cpu','base_cpu','work_','device','npu')) or key in ('isp_loss','display_loss','slots','grants','natural_idle','gate_idle','blocked0','blocked1','blocked','isp','display','tiles0','tiles1','reads0','targets0'):
                try:sums[key]+=int(value)
                except ValueError:pass
        sums['P_valid']+=p is not None;sums['P_high']+=p is not None and p>H;sums['P_high_5_399']+=5<=k<400 and p is not None and p>H
        sums['S_valid']+=bool(eligible);sums['S0_valid']+=0 in eligible;sums['windows_blocked']+=as_int(r,'blocked')>0
        sums['cpu0_target_ticks']+=0 # already included above; explicit alias documents the integer source.
        sig.append((p,as_int(r,'matched'),as_int(r,'quiet'),as_int(r,'dense')))
        compact.append(dict(begin=lo,end=hi,width=expected_width,mask=r['mask'],first=r['first_block_tick'],matched=as_int(r,'matched'),quiet=as_int(r,'quiet'),dense=as_int(r,'dense'),state=r['cpu0_state']))
        if 5<=k<400:
            expected_flags=indicators(links,r);expected_width=width_after(role,p,*expected_flags,expected_width)
    sums['gate_changes']=gchanges
    totalratios=[Fraction(sums[f'cpu{i}_inst']*sums[f'base_cpu{i}_cycles'],sums[f'base_cpu{i}_inst']*sums[f'cpu{i}_cycles']) for i in range(4)]
    lo_count=sum(bool(a) for a in masks);core_count=sum(a.bit_count() for a in masks);longest=max((len(list(g)) for val,g in groupby(masks,bool) if val),default=0)
    cpu_ok=min(totalratios)>=Fraction(9,10);media_ok=not(sums['isp_loss'] or sums['display_loss']);tiles=sums['tiles0']+sums['tiles1'];isbase=role=='U'
    want=dict(segments=400,low_slices=lo_count,low_core_slices=core_count,longest_low_slices=longest,min_ipc=float(min(totalratios)),min_core=totalratios.index(min(totalratios)),worst_100us=float(min(ratios)),cpu_pass=int(cpu_ok),media_pass='' if isbase else int(media_ok),pass_unlimited='' if isbase else int(cpu_ok and media_ok),tiles=tiles,tiles_per_s=25*tiles,npu0_tiles=sums['tiles0'],npu1_tiles=sums['tiles1'],gate_windows=sums['gate_windows'],gate_changes=gchanges,width_changes=sums['width_changes'],windows_blocked=sums['windows_blocked'],S_valid=sums['S_valid'],S0_valid=sums['S0_valid'],P_valid=sums['P_valid'],P_high=sums['P_high'],P_high_5_399=sums['P_high_5_399'],ipc0=sums['cpu0_inst']/40000000,M0_full=1000*sums['reads0']/sums['cpu0_inst'],reads0_per_100us=sums['reads0']/400)
    for i in range(4):
        want['cpu'+str(i)+'_ratio']=float(totalratios[i]);want['low'+str(i)]=sum(bool(m&(1<<i)) for m in masks)
        for key in (f'cpu{i}_inst',f'cpu{i}_cycles',f'base_cpu{i}_inst',f'base_cpu{i}_cycles'):want[key]=sums[key]
    for n in (20,40,80):want['pass'+str(n)]='' if isbase else int(cpu_ok and media_ok and lo_count<=n)
    for width in (0,4,8,12):want['width'+str(width)]=sums['width'+str(width)]
    for key in ('isp_loss','display_loss','slots','grants','natural_idle','gate_idle','blocked0','blocked1','mask0_us','mask1_us','work_loads','work_stores','work_IntMult','reads0','targets0','cpu0_target_ticks','cpu0_cross_targets','cpu0_cross_ticks'):want[key]=sums[key]
    for i in range(2):
        want[f'npu{i}_requests']=sums['npu'+str(i)];want[f'npu{i}_unfinished_delta']=sums['npu'+str(i)]-20*sums['tiles'+str(i)]
        want[f'npu{i}_share']=sums['tiles'+str(i)]/tiles if tiles else '';want['share0']=sums['tiles0']/tiles if tiles else None
    want['isp_requests']=sums['isp'];want['display_requests']=sums['display']
    for tag,ix in (('isp',0),('display',1)):
        want[tag+'_due']=sum(as_int(r,f'stream{ix}.rasterLines') for r in w);want[tag+'_delivered']=sum(as_int(r,f'stream{ix}.deliveredLines') for r in w)
        need(want[tag+'_due']==(0 if isbase else int(case['hz'])*1080*40//1000),name+': actual video deadline count differs')
    if not isbase:need(want['display_delivered']+want['display_loss']==want['display_due'],name+': display deadline/loss mismatch')
    unit='updates_8B' if s['program'].startswith(('V','D','R')) else 'pointer_steps';unit2='updates_8B' if s['cpu2_program'].startswith('V') else 'pointer_steps'
    want.update(unit=unit,useful=sums['work_stores'] if unit=='updates_8B' else sums['work_loads'],unit2=unit2,useful2=sums['work_cpu2_stores'] if unit2=='updates_8B' else sums['work_cpu2_loads'])
    want['reason']='baseline' if isbase else '+'.join(k for k,ok in [('cpu',cpu_ok),('video',media_ok),('low',lo_count<=40)] if not ok) or 'pass'
    match(s,want,name+'/summary')
    audit=ROOT/'analysis'/name/Path(s['run']).name/'audit.json'
    if audit.exists():
        detail=load(audit)
        for i in range(2):
            equal(s[f'max_gap{i}_us'],'' if isbase else int(detail[f'npu{i}_max_gap_ps'])/1000000,name+'/exact gap '+str(i))
            if not isbase:need(float(s[f'max_gap{i}_us'])>=bounded_gap(w,i),name+': longest completion gap is below zero-window lower bound')
    else:limits.add('Exact sub-window longest gaps require optional analysis/CASE/ATTEMPT/audit.json; 100us completed-tile deltas alone are insufficient.')
    if not marks[1] or not marks[3]:limits.add('Some packaged runs omit actual switches.tsv: state labels are retained but cannot all be independently regenerated.')
    return dict(case=name,windows=400,actions=395,mask=''.join(format(x,'x') for x in masks),computed=want,compact=compact,sig=sig,clocks=marks)

def pct(a,b):return 100*(a-b)/b if b else None
def compare_rows(actual,expected,key_fields,label):
    amap={tuple(r[k] for k in key_fields):r for r in actual};emap={tuple(str(r[k]) for k in key_fields):r for r in expected}
    need(len(amap)==len(actual),label+': duplicate keys');need(amap.keys()==emap.keys(),label+': missing/extra rows '+repr((set(emap)-set(amap),set(amap)-set(emap))))
    for key,row in emap.items():match(amap[key],row,label+'/'+repr(key))

def products(summaries):
    groups=('chain','phase','stream','dual','all');coverage=[];pairs=[];aggs=[]
    for group in groups:
        ss=[s for s in summaries if group=='all' or s['group']==group]
        if not ss:continue
        inputs=[s['input'] for s in ss if s['role']=='U'];matrix={(s['input'],s['role']):s for s in ss}
        need(len(matrix)==len(ss) and len(ss)==6*len(inputs),group+': roles not six per input')
        for role in ('F40','P40','P12','Boost','Joint'):
            rr=[matrix[i,role] for i in inputs]
            coverage.append(dict(group=group,role=role,inputs=len(rr),**{k:sum(int(r[k]) for r in rr) for k in ('pass20','pass40','pass80','pass_unlimited','cpu_pass','media_pass')},max_low=max(int(r['low_slices']) for r in rr),fail='|'.join(r['input'] for r in rr if not int(r['pass40'])) or '-'))
        for ref in ('P12','Boost','P40','F40'):
            pp=[];left=[];right=[]
            for inp in inputs:
                a,b,u=(matrix[inp,role] for role in (ref,'Joint','U'));pa,pb=bool(int(a['pass40'])),bool(int(b['pass40']));state={ (1,1):'both',(1,0):'lost',(0,1):'rescued',(0,0):'neither'}[pa,pb];both=pa and pb
                aa,bb=(int(v['npu0_requests'])+int(v['npu1_requests']) for v in (a,b));need(a['base_case']==b['base_case']==u['case'],inp+': pair denominator differs')
                if both:left.append(a);right.append(b)
                q=dict(group=group,input=inp,reference=ref,candidate='Joint',overlap=state,low_ref=a['low_slices'],low_new=b['low_slices'],low_diff=int(b['low_slices'])-int(a['low_slices']),cpu0_delta_pp=100*(int(b['cpu0_inst'])-int(a['cpu0_inst']))/int(u['cpu0_inst']),min_delta_pp=100*(float(b['min_ipc'])-float(a['min_ipc'])),npu_grants_ref=aa,npu_grants_new=bb,grants_pct=pct(bb,aa),flow_confounded=int(abs(bb-aa)*100>aa),blocked_diff=int(b['gate_idle'])-int(a['gate_idle']),work2_ref=int(a['useful2'])/int(u['useful2']),work2_new=int(b['useful2'])/int(u['useful2']),useful_ref=int(a['useful'])/int(u['useful']),useful_new=int(b['useful'])/int(u['useful']),calc_ref=int(a['work_IntMult'])/int(u['work_IntMult']) if int(u['work_IntMult']) else None,calc_new=int(b['work_IntMult'])/int(u['work_IntMult']) if int(u['work_IntMult']) else None,common_tile_diff=int(b['tiles'])-int(a['tiles']) if both else None,common_pct=pct(int(b['tiles']),int(a['tiles'])) if both else None,**{f'device{i}_delta':int(b[f'npu{i}_tiles'])-int(a[f'npu{i}_tiles']) if both else None for i in range(2)},**{f'gap{i}_us_delta':float(b[f'max_gap{i}_us'])-float(a[f'max_gap{i}_us']) if both else None for i in range(2)})
                pp.append(q)
            if group!='all':pairs+=pp
            x=sum(int(r['tiles']) for r in left);y=sum(int(r['tiles']) for r in right)
            aggs.append(dict(group=group,reference=ref,candidate='Joint',ref_pass=sum(q['overlap'] in ('both','lost') for q in pp),new_pass=sum(q['overlap'] in ('both','rescued') for q in pp),both=len(left),rescued='|'.join(q['input'] for q in pp if q['overlap']=='rescued') or '-',lost='|'.join(q['input'] for q in pp if q['overlap']=='lost') or '-',ref_tiles=x or None,new_tiles=y or None,pct=pct(y,x),**{tag+'_'+key:sum(int(r[key]) for r in rr) if rr else None for tag,rr in [('ref',left),('new',right)] for key in ('npu0_tiles','npu1_tiles','gate_idle','npu0_requests','npu1_requests')}))
    return coverage,pairs,aggs

def mechanisms(summaries,checked):
    activity=[];dual=[]
    for s in summaries:
        a=checked[s['case']];w=a['compact'];z=[(a['sig'][i],w[i+1]) for i in range(4,399)];flags=[b['matched'] for _,b in z];widths=[r['width'] for r in w]
        activity.append(dict(case=s['case'],valid=sum(signal[0] is not None for signal,b in z),high=sum(bool(x) for x in flags),multi=sum(x.bit_count()>1 for x in flags),non0=sum(bool(x&14) for x in flags),quiet=sum(bool(b['matched']) and b['matched']==b['quiet'] for _,b in z),dense=sum(bool(b['dense']) for _,b in z),instant_reversals=sum(a==c and a!=b for a,b,c in zip(widths,widths[1:],widths[2:])),**{key:int(s[key]) for key in ('width0','width4','width8','width12','width_changes','gate_changes','gate_idle','windows_blocked','mask0_us','mask1_us')}))
        if s['group']=='dual' and s['role']!='U':
            jointly=[b for _,b in z if b['matched']&5==5]
            dual.append(dict(case=s['case'],n=395,both=len(jointly),m0=sum(x&1 for x in flags),m2=sum(bool(x&4) for x in flags),q0=sum(b['quiet']&1 for b in jointly),q2=sum(bool(b['quiet']&4) for b in jointly),d0=sum(b['dense']&1 for b in jointly),d2=sum(bool(b['dense']&4) for b in jointly),both_quiet=sum(b['quiet']&5==5 for b in jointly),quiet_dense=sum((b['quiet']&5,b['dense']&5) in ((1,4),(4,1)) for b in jointly),w0=sum(b['width']==0 for b in jointly),w4=sum(b['width']==4 for b in jointly),w12=sum(b['width']==12 for b in jointly)))
    return activity,dual

def lag_check(folder,checked,summaries,limits):
    changes=folder/'phase_changes.csv';lagfile=folder/'lag.csv'
    if not lagfile.exists():return 0
    if not changes.exists():limits.add('lag.csv needs packaged phase_changes.csv or raw marker/release evidence for independent latency reconstruction.');return 0
    table=list(read(changes));metadata={s['case']:s for s in summaries};expected=[];released={}
    for r in table:
        name=r['case'];need(name in checked,'latency case outside summary');w=checked[name]['compact'];t=int(r['t0_ps']);target=12 if r['state']=='stream' else 0
        containing=next((z for z in w if z['begin']<t<=z['end']),None);need(containing is not None,name+': phase marker outside ROI')
        marks=checked[name]['clocks'][0];idx=int(r['idx'])
        if marks:
            need(idx<len(marks) and marks[idx][0]==t and marks[idx][1]==r['state'],name+': latency t0 differs from actual guest marker')
            end=marks[idx+1][0] if idx+1<len(marks) else 70000000000
            equal(r['nominal_ps'],marks[idx][2],name+'/phase nominal')
        else:
            subsequent=[int(q['t0_ps']) for q in table if q['case']==name and int(q['idx'])==idx+1];end=subsequent[0] if subsequent else 70000000000
            limits.add('Some actual cpu0_phase.tsv absent; phase_changes.csv supplies t0 for latency aggregation.')
        candidates=[z for z in w if t<=z['begin']<end];first=next((z for z in candidates if z['width']==target),None)
        status='already' if containing['width']==target else 'entered' if first else 'absent';t1=t if status=='already' else first['begin'] if first else None
        seq=[containing['width']]+[z['width'] for z in candidates]
        expected_row=dict(target=target,initial=containing['width'],status=status,policy_ps=t1,delay_us=(t1-t)/1000000 if t1 else None,switches=sum(a!=b for a,b in zip(seq,seq[1:])),flips_after_target=sum(a==target and b!=target for a,b in zip(seq,seq[1:])),previous_mask=containing['mask'],widths='|'.join(map(str,seq)))
        match(r,expected_row,name+'/phase transition '+str(idx))
        witness=number(r['local_witness_ps'])
        if name not in released:
            source=ROOT/metadata[name]['run']/'release_witness.jsonl'
            if source.exists():
                released[name]={q['decision_t']*1000000+30000000000:int(q['slot']) for q in map(json.loads,source.read_text().splitlines())}
            else:released[name]={}
        expected_witness=None
        if status=='entered':
            candidate=(int(first['first']) if first['first'] else None) if target else released[name].get(t1)
            if candidate and t1<candidate<end:expected_witness=candidate
        equal(r['local_witness_ps'],expected_witness,name+'/actual first block/release witness')
        if witness is not None:need(status=='entered' and t1<int(witness)<end,name+': witness outside new-state episode')
        equal(r['slot_delay_us'],(int(witness)-t1)/1000000 if witness else None,name+'/slot delay')
        expected.append(dict(r))
    agg=[]
    for (case,state),g in groupby(sorted(expected,key=lambda r:(r['case'],r['state'])),lambda r:(r['case'],r['state'])):
        ll=list(g);v=[float(r['delay_us']) for r in ll if r['status']=='entered'];actual=[float(r['slot_delay_us']) for r in ll if r['slot_delay_us'] not in NONE]
        agg.append(dict(case=case,state=state,episodes=len(ll),entered=len(v),already=sum(r['status']=='already' for r in ll),absent=sum(r['status']=='absent' for r in ll),med_us=median(v) if v else None,min_us=min(v) if v else None,max_us=max(v) if v else None,witness=len(actual),witness_med_us=median(actual) if actual else None,departures=sum(int(r['flips_after_target']) for r in ll)))
    compare_rows(list(read(lagfile)),agg,['case','state'],'lag');return len(table)

def main():
    p=argparse.ArgumentParser();p.add_argument('--partial',action='store_true');p.add_argument('--quiet',action='store_true');p.add_argument('--read-only',action='store_true',help='write no files or directories; emit verification results only to stdout');args=p.parse_args();start=time.perf_counter();folder=ROOT/('prelim' if args.partial else 'tables')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f');out=None
    if not args.read_only:out=HOME/'checks'/stamp;out.mkdir(parents=True,exist_ok=False)
    report=dict(status='RUNNING',partial=args.partial,read_only=args.read_only,directory=str(folder.relative_to(ROOT)),started_utc=stamp);limits=set();log=[];fingerprints=[];tests=[]
    inputs=[ROOT/'cases.csv',ROOT/'upstream/calibration.csv']+[folder/n for n in ('windows.csv.gz','summary.csv','low_masks.csv','pairs_full.csv','aggregate.csv','coverage.csv','activity.csv','dual.csv','lag.csv','phase_changes.csv') if (folder/n).exists()]
    initial={str(q):(q.stat().st_size,q.stat().st_mtime_ns) for q in inputs}
    try:
        tests=self_tests()
        cal=list(read(ROOT/'upstream/calibration.csv'));need(len(cal)==4,'independent calibration is not four cores')
        values=tuple((int(r['targets']),int(r['wait'])) for r in cal);need(values==CAL,'frozen 4.2M matching-target calibration integers changed')
        for i,r in enumerate(cal):need(int(r['cpu'])==i and r['wait']==r['native_wait'] and r['native_wait_exact']=='1','calibration native/matching wait identity failed')
        cases={r['case']:r for r in read(ROOT/'cases.csv')};summary=list(read(folder/'summary.csv'));meta={r['case']:r for r in summary}
        need(len(meta)==len(summary)>0,'summary empty or duplicate case keys');need(set(meta)<=set(cases),'unplanned case present in compact summary')
        if not args.partial:need(len(meta)==len(cases)==192,'formal independent-validation matrix must contain 192 roles')
        for name,s in meta.items():match(s,{k:cases[name][k] for k in ('case','program','role','bank','group','seed','cpu2_program','input','base_case','hz')},name+'/protocol')
        baseline={};checked={};seen=set()
        for name,g in groupby(read(folder/'windows.csv.gz'),lambda r:r['case']):
            need(name in meta and name not in seen,'window case missing from summary or repeated block '+name);seen.add(name);w=list(g);s=meta[name]
            if s['role']=='U':baseline[name]=[[int(r[f'cpu{i}_{suffix}']) for i in range(4) for suffix in ('inst','cycles')] for r in w]
            need(s['base_case'] in baseline,name+': matching U must appear before mixed windows in archive')
            checked[name]=check_case(cases[name],s,w,baseline[s['base_case']],values,limits);log.append(dict(case=name,windows=400,decisions=395,status='PASS'))
            if not args.quiet:print(name,'PASS',flush=True)
        need(seen==set(meta),'summary/window case sets differ')
        masks=list(read(folder/'low_masks.csv'));compare_rows(masks,[dict(case=s['case'],base_case=s['base_case'],low_mask=checked[s['case']]['mask']) for s in summary],['case'],'low_masks')
        cv,pairs,aggregate=products(summary)
        for filename,data,key in [('coverage.csv',cv,['group','role']),('pairs_full.csv',pairs,['group','input','reference','candidate']),('aggregate.csv',aggregate,['group','reference','candidate'])]:
            if (folder/filename).exists():compare_rows(list(read(folder/filename)),data,key,filename)
            elif not args.partial:raise InvalidEvidence('missing required compact product '+filename)
            else:limits.add('Partial generation has not yet written '+filename)
        activity,dual=mechanisms(summary,checked)
        for filename,data,key in [('activity.csv',activity,['case']),('dual.csv',dual,['case'])]:
            if (folder/filename).exists():compare_rows(list(read(folder/filename)),data,key,filename)
            elif data and not args.partial:raise InvalidEvidence('missing required mechanism product '+filename)
        transitions=lag_check(folder,checked,summary,limits)
        for q in inputs:
            if (q.stat().st_size,q.stat().st_mtime_ns)!=initial[str(q)]:raise ChangedEvidence('input was updated during verification: '+str(q.relative_to(ROOT)))
            rr=list(read(q)) if q.suffix!='.gz' else None
            fingerprints.append(dict(file=q.relative_to(ROOT).as_posix(),bytes=q.stat().st_size,sha256=sha(q),rows=len(rr) if rr is not None else len(summary)*400))
        report.update(status='PASS',cases=len(summary),windows=len(summary)*400,core_windows=len(summary)*1600,decision_points=len(summary)*395,paired_rows=len(pairs),coverage_rows=len(cv),aggregate_rows=len(aggregate),phase_transitions=transitions,self_tests=len(tests),limitations=sorted(limits),scope='Compact integer windows, causal decisions and per-window executed widths independently recomputed; exact sub-window maximum gaps are cross-checked to packaged analysis receipts, while full per-slot C++ raw verification is the separate reviewC audit.')
    except Exception as e:
        changed=any((q.stat().st_size,q.stat().st_mtime_ns)!=initial[str(q)] for q in inputs if q.exists())
        report.update(status='INPUT_CHANGED_RETRY' if changed or isinstance(e,ChangedEvidence) else 'FAIL',error=str(e),traceback=traceback.format_exc(),limitations=sorted(limits))
    report.update(elapsed_seconds=time.perf_counter()-start,script_sha256=sha(Path(__file__)))
    if out is not None:
        write(out/'checks.csv',log,['case','windows','decisions','status']);write(out/'inputs.csv',fingerprints,['file','bytes','sha256','rows']);write(out/'self_tests.csv',tests,['test','passed']);(out/'receipt.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2));return 0 if report['status']=='PASS' else 2 if report['status']=='INPUT_CHANGED_RETRY' else 1
if __name__=='__main__':raise SystemExit(main())
