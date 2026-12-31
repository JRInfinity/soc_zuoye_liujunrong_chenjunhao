"""Portable, read-only, no simulator. Python 3.10+ with assertions enabled."""
import csv, hashlib, sys, json, io, os, re, itertools, subprocess, struct, gzip
from pathlib import Path
from fractions import Fraction as F
from collections import Counter
if not __debug__: raise RuntimeError('Do not use -O')
R=Path(__file__).resolve().parent
def get(p):
    with (R/p).open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
def bycase(p):
    x=get(p); out={v['case']:v for v in x}; assert len(out)==len(x),p
    return out
def digest(path,compressed=False):
    h=hashlib.sha256();n=0
    with (gzip.open if compressed else open)(R/path,'rb') as f:
        while True:
            b=f.read(1024*1024)
            if not b:break
            n+=len(b);h.update(b)
    return n,h.hexdigest()
def load(p):return json.loads((R/p).read_text(encoding='utf-8'))
def sig(p):
    with open(R/p,encoding='utf-8-sig',newline='') as f:
        rows=list(csv.reader(f))
    assert rows and all(len(r)==len(rows[0]) for r in rows),p
    s=io.StringIO(newline='');csv.writer(s,lineterminator='\n').writerows(rows)
    return (len(rows)-1,len(rows[0]),hashlib.sha256(s.getvalue().encode()).hexdigest())
def data(p):
    path=R/p
    with (gzip.open(str(path)+'.gz','rt') if not path.is_file() else path.open()) as f:return [json.loads(l) for l in f]
def check_map(run,r):
    m=load(run/'mapping.json')
    p=m['cpu_pages'];a,b=m['npu_pages']
    assert m['cpu_va']==0x60000000 and m['cached'] and len(a)==len(b)==17 and len(p)==1024
    assert len(set(a+b+p))==1058 and all(not x%4096 for x in a+b+p)
    bank=lambda x:x//8192%16
    assert set(map(bank,a))=={0} and set(map(bank,b))=={1}
    assert not set(v//131072 for v in a+b).intersection(x//131072 for x in p)
    assert Counter(map(bank,p))==Counter({0:int(r['b0']),1:int(r['b1'])})
    assert hashlib.sha256(struct.pack('<1024Q',*p)).hexdigest()==m['cpu_map_sha256']
    return hashlib.sha256((R/run/'mapping.json').read_bytes()).hexdigest()
def vote(v,mode,old):
    u=[sum(a) for a in v];t=[];vs=[0,0];valid=0;ds=['NA']*4
    for i in range(4):
        if u[i]<32 or min(u[4:])<32:continue
        valid|=1<<i
        s=[F(sum(a*b for a,b in zip(v[i],v[j])),u[i]*u[j]) for j in [4,5]]
        a=sum(s)/2;d=s[0]-s[1];ds[i]=str(d); t.append((a,a+abs(d)/2))
        if abs(d)>F(1,4):vs[int(d<0)]|=1<<i
    y='a' if bool(vs[0])==bool(vs[1]) else str(int(bool(vs[1])))
    if t:
        A,P=map(max,zip(*t))
        on=A>=F(1,4) if mode=='arr' else 100*P>{'prr80':80,'prr90':90}.get(mode,85)
    else:A=P='NA';on=old
    act='off' if not on else y if mode=='pd' and y!='a' else 'rr'
    return valid,str(A),str(P),ds,vs,y,act
def check_gate(r,run,seg,folder):
    mode=r['mode'];online=mode in ('arr','prr','pd','prr80','prr90')
    signals=data(run/'bank_decisions.jsonl')
    first={t:(a,b) for t,a,b in data(run/'first_block.jsonl')}
    ex=get(folder/'execution.csv');x=get(folder/'overlap_100us.csv')
    assert len(x)==len(ex)==400 and len(signals)==(395 if online else 0)
    on=0;acts=[];y=[];changed=0;missing=0
    def vector(k,key):return list(map(int,x[k][key].split('|')))
    edges=data(run/'edges.jsonl')
    assert len(edges)==(4001 if online or mode=='alt' else 401)
    for k,e in enumerate(ex):
        code='rr' if mode=='alt' else 'off'
        if online and k>=5:
            raw=signals[k-5]
            v=[[sum(z) for z in zip(*(vector(j,key) for j in range(k-5,k)))] for key in 'c0 c1 c2 c3 n0 n1'.split()]
            assert raw['vectors']==v and raw['t']==k*100 and raw['old']==on and raw['n']==list(map(sum,v))
            valid,A,P,D,vs,dir_,code=vote(v,mode,on)
            assert (raw['valid'],raw['A'],raw['P'],raw['D'],[raw['v0'],raw['v1']],raw['direction'],raw['action'])==(valid,A,P,D,vs,dir_,code)
            y.append(dir_);missing+=int(not valid)
        changed+=int((code!='off')!=on)
        on=int(code!='off');acts.append(code)
        assert e['action']==code and int(e['enable'])==on
        assert (k*100 in first)==(int(seg[k]['gate_idle'])>0)
        if k*100 in first:
            a,b=first[k*100];d=0 if a[1]==1 else 1
            assert int(e['first_block_tick'])==b[0]==a[4]==a[0]+40000 and b[9]==a[9]+1 and b[14+d]==a[14+d]+1
            assert a[9]==edges[k*10][1][9]
    assert len(first)==int(r['windows_blocked'])
    for key,val in dict(changes=changed,gate_windows=400-acts.count('off'),only0=acts.count('0'),only1=acts.count('1'),rr=acts.count('rr'),missing=missing,vote0=y.count('0'),vote1=y.count('1'),abstain=y.count('a')).items():assert int(r[key])==val,(key,val,r[key])
    overlap=[0,0];blocks=[0,0];same=0
    for (t,a,m,_,_,p),(te,b,post,*_) in zip(edges,edges[1:]):
        assert a[0]==25_000_000_000+t*1_000_000 and b[1]==m and p==int(r['initial_period'])==a[5] and not a[2]
        code=acts[t//100];on=code!='off' and t%20<4
        assert m==(1<<((t//20)%2 if code=='rr' else int(code)) if on else 0)
        n=0 if not a[4] else 1+(b[0]-a[4])//(p*1000)
        assert n==b[6]-a[6] and b[4]==a[4]+n*p*1000
        if n and b[0]+p*1000==b[4] and post!=m:same+=1
        assert b[16:18]==a[16:18]
        for j in range(2):
            blocks[j]+=b[14+j]-a[14+j]
            if m>>j&1:overlap[j]+=te-t;assert b[18+j]==a[18+j]
            else:assert b[14+j]==a[14+j]
    assert same==int(r['same_tick'])
    assert overlap==[int(r['mask%d_us'%j]) for j in range(2)] and blocks==[int(r['blocked%d'%j]) for j in range(2)]
    return len(signals),len(first),len(edges)
def validate(lines,subset=False):
    mem={};dec=blocks=edges=0
    def batch(c):return Path('analysis')/c/lines[c]['attempt']
    for c,r in lines.items():
        f=batch(c);d=Path(r['run']);a=load(f/'audit.json')
        rr=load(d/'run.json')
        assert rr['dma_policy']=='rt' and rr['budget_period']==int(r['initial_period'])
        assert (rr['roi_start'],rr['roi_end'],rr['dma_launch_tick'])==(25000000000,65000000000,24950000000)
        assert load(d/'receipt.json')['exit']==0 and rr['cause']=='simulate() limit reached'
        assert check_map(d,r)==digest(Path(r['base_run'])/'mapping.json')[1]
        mem[c]=get(f/'segments_100us.csv')
        assert len(mem[c])==400
        assert int(r['segments'])==400 and not a['borrowed0']+a['borrowed1']
        ds,bs,es=check_gate(r,d,mem[c],f)
        dec+=ds;blocks+=bs;edges+=es
    masks=bycase('low_masks.csv') if not subset else None
    for c,r in lines.items():
        u=lines[r['base_case']];assert u['addr']==r['addr'] and u['mode']=='cpu-only'
        ref=mem[u['case']];seg=mem[c]
        low=[];ls=[0]*4;credit=get(batch(c)/'credits.csv')
        assert len(credit)==800
        for k,(s,b) in enumerate(zip(seg,ref)):
            assert int(s['begin_tick'])==int(b['begin_tick'])==25000000000+k*100000000
            assert int(s['end_tick'])==int(b['end_tick'])==25100000000+k*100000000
            mask=0
            for i in range(4):
                pre='cpu%d_'%i
                def ck(x):return int(s[pre+x])
                def bk(x):return int(b[pre+x])
                assert ck('cycles')==bk('cycles')==100000
                if ck('inst')*10*bk('cycles')<9*bk('inst')*ck('cycles'):
                    mask|=1<<i;ls[i]+=1
                assert ck('target_ticks')==ck('native_miss_ticks')>=ck('cross_ticks')
                dev='device%d_'%i
                def ct(x):return int(s[dev+x])
                assert ct('new')-ct('accept')==ct('retained_delta')==ct('rejected')-ct('retry')
                assert ct('accept')-ct('response')==ct('inflight_delta')
                if i<2:
                    t=credit[k*2+i]
                    assert (int(t['npu']),int(t['slice']))==(i,k+1)
                    assert ct('new')==int(t['issued'])==int(t['tiles'])*20+int(t['uncompleted_credit_delta'])
            assert sum(int(s['device%d_new'%i]) for i in range(4))==int(s['dma_budget.grants'])
            assert int(s['dma_budget.grants'])+int(s['natural_idle'])+int(s['gate_idle'])==int(s['dma_budget.slots'])
            low.append(format(mask,'x'))
        if masks:assert ''.join(low)==masks[c]['low_mask']
        n=sum(z!='0' for z in low)
        assert ls==[int(r['low%d'%i]) for i in range(4)] and n==int(r['low_slices']) and sum(ls)==int(r['low_core_slices'])
        totals=Counter()
        for s in seg: totals.update({k:int(v) for k,v in s.items()})
        ok=True
        for i in range(4):
            key='cpu%d_'%i
            ix,cy=key+'inst',key+'cycles'
            assert totals[ix]==int(r[ix]) and totals[cy]==int(r[cy])==int(u[cy])==40000000
            ratio=F(totals[ix]*int(u[cy]),int(u[ix])*totals[cy]);ok&=ratio>=F(9,10)
            assert float(ratio)==float(r[key+'ratio'])
            assert r['base_'+ix]==u[ix]
        for j in range(2):
            assert totals['npu%d.completedTiles'%j]==int(r['npu%d_tiles'%j])
            assert totals['stream%d.%sLines'%(j,'underflow' if j else 'overflow')]==int(r['display_loss' if j else 'isp_loss'])
        for j,k in enumerate(['npu0','npu1','isp','display']):
            assert totals['device%d_new'%j]==int(r[k+'_requests'])
        if r['mode']=='cpu-only':
            assert not int(r['grants']) and r['pass40']=='' and n==0
        else:
            assert int(r['isp_due'])==int(r['display_due'])==3240
            ok=ok and int(r['isp_loss'])==int(r['display_loss'])==0
            for bound in [20,40,80,400]:
                assert int(r['pass'+('_unlimited' if bound==400 else str(bound))])==int(ok and n<=bound)
        assert totals['dma_budget.slots']==int(r['slots']) and totals['dma_budget.grants']==int(r['grants'])
    print('checked',len(lines),'roles',400*len(lines),'windows',dec,'decisions',blocks,'first affected slots',edges,'edges')
    if not subset:assert len(lines)==45 and dec==9875
def checks(orig=False):
    if (R/'contents.csv').is_file():
        items=get('contents.csv')
        for item in items:
            p=Path(item['path']);assert not p.is_absolute() and '..' not in p.parts
            assert digest(p)==(int(item['bytes']),item['sha256']),p
        print('ZIP individual hashes',len(items),'OK')
    for row in get('fingerprints.csv'):
        assert sig(row['file'])==(int(row['rows']),int(row['cols']),row['sha256']),row
    for row in get('transfer/fingerprints-part01.csv'):
        parts=sorted((R/'transfer').glob(Path(row['file']).stem+'-part*.csv'))
        def read_csv(p):
            with p.open(encoding='utf-8',newline='') as f:return list(csv.reader(f))
        x=read_csv(R/row['file'])
        assert parts and all(read_csv(p)[0]==x[0] for p in parts)
        assert [y for p in parts for y in read_csv(p)[1:]]==x[1:]
        assert sig(row['file'])==(int(row['rows']),int(row['cols']),row['sha256'])
    for row in get('run_inputs.csv')+get('replay_dependencies.csv'):
        assert digest(row['copy'])==(int(row['bytes']),row['sha256'])
    assert digest('PROTOCOL.md')[1]=='16f38d180c767068da28cfbe5807a95d97694af7ae6810d90c7a479a61deb2a8'
    a=get('attempts.csv');assert len({(r['case'],r['attempt']) for r in a})==len(a)
    science=bycase('summary.csv');selected=0
    for rec in a:
        folder=Path(rec['path']);rc=load(folder/'receipt.json')
        assert digest(folder/'command.txt')[1]==rec['command_sha256']
        assert (rc['case'],rc['attempt'],rc['started'],rc['ended'],str(rc['exit']))==tuple(rec[k] for k in ('case','attempt','started','ended','exit'))
        if rec['selected']=='1':
            assert rc['exit']==0 and rc['archive']=='verified' and digest(folder/'config.ini')[1]==rec['config_sha256']
            selected+=1
            if rec['kind']!='smoke':assert rec['path']==science[rec['case']]['run']
    assert selected==50 and len(science)==45 and sum(r['kind']=='main' for r in science.values())==35
    print('receipt checks',len(a),'starts',selected,'selected, incl. 5 smoke')
    if orig:
        for item in get('raw_files.csv'):
            p=item['path']
            assert digest(p)==(int(item['bytes']),item['sha256']),p
            if item['codec']=='gzip':assert digest(p,True)==(int(item['raw_bytes']),item['raw_sha256']),p
        for line in (R/'frozen_inputs.sha256').read_text().splitlines():
            val,path=line.split('  ',1)
            assert digest(path)[1]==val,path
        print('raw and frozen originals checked on host')
    validate(science)
    bench=bycase('review/independent.csv')
    assert set(bench)==set(science) and len(get('regression.csv'))==16
    assert bycase('review/low_masks.csv')==bycase('low_masks.csv')
    for c,y in bench.items():
        x=science[c]
        for key in ('low_slices','low_core_slices','grants','slots','npu0_tiles','npu1_tiles','gate_idle','isp_loss','display_loss','decisions'):
            assert int(x[key])==int(y[key]),(c,key)
        if x['mode']=='cpu-only':continue
        for key in ('pass20','pass40','pass80','pass_unlimited'):assert int(x[key])==int(y[key]),(c,key)
        for i in range(2):
            assert int(y[f'npu{i}_new'])==int(x[f'npu{i}_requests'])
            assert int(y[f'npu{i}_max_gap_ps'])==F(x[f'max_gap{i}_us'])*1000000
        assert int(x['gate_windows'])==int(y['on_windows'])
        assert F(x['P_full'])==F(y['P']) and F(x['A_exact'])==F(y['A'])
    for row in get('regression.csv'):assert row['snapshots']=='401' and row['native_segments']=='400' and row['differences']=='0'
    for row in get('coverage.csv'):
        same=[v for v in science.values() if v['mode']==row['mode']]
        assert len(same)==5
        for k in ['pass20','pass40','pass80','pass_unlimited','tiles','npu_requests','gate_windows','changes']:assert sum(int(x[k]) for x in same)==int(row[k])
    for row in get('contrast.csv'):
        lhs=[(x,science[x['input']+'-'+row['ref']]) for x in science.values() if x['mode']==row['mode']]
        ok=[(a,b) for a,b in lhs if a['pass40']==b['pass40']=='1']
        assert len(ok)==int(row['common']) and sum(int(a['tiles']) for a,b in ok)==int(row['common_tiles']) and sum(int(b['tiles']) for a,b in ok)==int(row['ref_tiles'])
    print('SOC54A OFFLINE PASS. No external simulation or network needed. Regression receipts 16/16.')
if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--pilot':
        validate(bycase('progress-tables/'+sys.argv[2]+'/summary.csv'),True)
    else:checks('--originals' in sys.argv)
