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
def integrity():
    if (R/'contents.csv').exists():
        entries=get('contents.csv')
        assert len({r['path'] for r in entries})==len(entries)
        for r in entries:
            p=R/r['path'];assert p.resolve().is_relative_to(R) and digest(p)==(int(r['bytes']),r['sha256']),p
        print('ZIP member SHA256 OK',len(entries))
    for p in ('frozen.sha256','model/sha256.txt','local_inputs.sha256'):
        for ln in (R/p).read_text().splitlines():
            h,k=ln.split('  ',1);assert digest(k)[1]==h,k
    if (R/'fingerprints.csv').is_file():
        for e in get('fingerprints.csv'):
            assert sig(e['file'])==(int(e['rows']),int(e['cols']),e['sha256']),e
    if '--raw' in sys.argv:
        idx=get('raw_files.csv')
        for e in idx:
            assert digest(e['path'])==(int(e['bytes']),e['sha256']),e
            if e['codec']!='identity':
                assert digest(e['path'],True)==(int(e['raw_bytes']),e['raw_sha256']),e
        print('Full archive SHA256 and gzip originals OK',len(idx))
def score(cases,meta,indep,masks):
    cache={}
    def pages(c):
        return load(Path(cases[c]['run'])/'mapping.json')
    def segments(c):
        if c not in cache:cache[c]=get(Path('analysis')/c/meta[c]['attempt']/'segments_100us.csv')
        return cache[c]
    stable=set();ctrl=set();pools=set();total=0
    for c,v in cases.items():
        m=meta[c];b=v['base_case'];u=cases[b];only=c==b
        assert only==(v['mode']=='cpu-only') and u['mode']=='cpu-only' and u['addr']==v['addr']
        assert m['path']==v['run'] and m['exit']=='0' and m['selected']=='1'
        raw=Path(v['run']);a=Path('analysis')/c/m['attempt']
        info=load(raw/'run.json');ref=load(Path(u['run'])/'run.json')
        assert info['binaries']==ref['binaries'] and info['workbegin_ticks']==ref['workbegin_ticks']
        assert info['cpu_count']==4 and info['memory_channels']==1 and info['clock_period_ticks']==1000
        assert info['budget_period']==int(v['initial_period']) and info['dma_policy']=='rt' and not info['feedback']
        assert info['dma_launch_tick']==24950000000 and info['roi_start']==25000000000 and info['roi_end']==65000000000
        mm=pages(c); assert mm==pages(b) and mm['cpu_va']==0x60000000 and mm['cached']
        cpu=mm['cpu_pages'];pp,qq=mm['npu_pages']
        assert len(pp)==len(qq)==17 and len(cpu)==1024 and len(set(cpu+pp+qq))==1058
        assert all(x%4096==0 and x//65536%2==0 for x in cpu+pp+qq)
        assert {x//8192%8 for x in pp}=={0} and {x//8192%8 for x in qq}=={1}
        assert set(x//131072 for x in cpu).isdisjoint(x//131072 for x in pp+qq)
        co=Counter(x//8192%8 for x in cpu)
        assert list(map(int,v['page_counts'].split('|')))==[co[i] for i in range(8)]
        stable.add(tuple(x & ~(7<<13) for x in cpu));ctrl.add(tuple(pp+qq));pools.add(mm['pool_base'])
        assert (co[0],co[1])==(int(v['b0']),int(v['b1']))
        ex=get(Path('review/cases')/c/m['attempt']/'segments.csv')
        ts=segments(c);bs=segments(b);cr=get(a/'credits.csv')
        assert len(ts)==len(bs)==len(ex)==400 and len(cr)==800
        mask=[];agg=Counter();minseg=F(100)
        for k,(one,two,z) in enumerate(zip(ts,bs,ex,strict=True),1):
            t={key:int(x) for key,x in one.items()};agg.update(t)
            assert int(z['slice'])==t['slice']==k and t['end_tick']==25000000000+100000000*k==t['begin_tick']+100000000
            mark=0
            for i in range(4):
                f=f'cpu{i}_'
                for field in ['inst','cycles','targets','target_ticks','cross_targets','cross_ticks','native_misses','native_miss_ticks']:
                    akey=f+field;assert int(z[akey])==t[akey] and int(z['base_'+akey])==int(two[akey]),(c,k,akey)
                assert t[f+'cycles']==int(two[f+'cycles'])==100000 and t[f+'target_ticks']==t[f+'native_miss_ticks']
                x=t[f+'inst']*int(two[f+'cycles']);y=t[f+'cycles']*int(two[f+'inst']);assert y>0
                if 10*x<9*y:mark|=1<<i
                minseg=min(minseg,F(x,y))
            assert int(z['mask'],16)==mark,(c,k,mark)
            mask.append(mark)
            assert t['dma_budget.slots']==int(z['slots'])==t['dma_budget.grants']+t['natural_idle']+t['gate_idle']
            assert t['dma_budget.grants']==int(z['grants'])==sum(t[f'device{i}_new'] for i in range(4))
            assert t['blocked0']+t['blocked1']==t['gate_idle'] and int(z['borrowed0'])==int(z['borrowed1'])==0
            for j,key in enumerate(['npu0','npu1','isp','display']):
                d='device'+str(j)+'_'
                assert t[d+'new']==int(z[key+'_new'])==t[d+'accept']+t[d+'retained_delta']
                assert t[d+'accept']==t[d+'response']+t[d+'inflight_delta']
                assert t[d+'rejected']-t[d+'retry']==t[d+'retained_delta']
                if j<2:
                    credit=cr[(k-1)*2+j]
                    assert int(credit['slice'])==k and int(credit['npu'])==j
                    assert int(credit['tiles'])==t[key+'.completedTiles']
                    assert t[d+'new']==int(credit['issued'])==20*int(credit['tiles'])+int(credit['uncompleted_credit_delta'])
        assert ''.join(format(x,'x') for x in mask)==masks[c]['low_mask']
        low=sum(x!=0 for x in mask)
        assert low==int(v['low_slices']) and sum(x.bit_count() for x in mask)==int(v['low_core_slices'])
        assert max((len(list(g)) for b0,g in itertools.groupby(mask,bool) if b0),default=0)==int(v['longest_low_slices'])
        assert float(minseg)==float(v['worst_100us'])
        for i in range(4):
            f=f'cpu{i}_'
            assert sum(1 for m0 in mask if m0&(1<<i))==int(v['low'+str(i)])
            assert agg[f+'inst']==int(v[f+'inst']) and agg[f+'cycles']==int(v[f+'cycles'])==40000000
            assert int(v['base_'+f+'inst'])==int(u[f+'inst']) and int(v['base_'+f+'cycles'])==40000000
            assert float(v[f+'ratio'])==agg[f+'inst']/int(u[f+'inst'])
        for j,key in enumerate(['npu0','npu1','isp','display']):
            assert agg[f'device{j}_new']==int(v[key+'_requests'])
            if j<2:
                assert agg[key+'.completedTiles']==int(v[key+'_tiles'])
                assert agg[f'device{j}_new']-20*int(v[key+'_tiles'])==int(v[key+'_unfinished_delta'])
                if not only: assert F(v[f'max_gap{j}_us'])*1000000==int(indep[c][key+'_gap_ps'])
        assert agg['stream0.overflowLines']==int(v['isp_loss']) and agg['stream1.underflowLines']==int(v['display_loss'])
        assert agg['dma_budget.slots']==int(v['slots']) and agg['dma_budget.grants']==int(v['grants'])
        assert int(v['tiles'])==int(v['npu0_tiles'])+int(v['npu1_tiles'])
        if only:
            assert int(v['grants'])==0 and not v['pass40'] and v['A']=='NA'
        else:
            assert int(v['isp_due'])==int(v['display_due'])==3240
            ok=all(10*int(v[f'cpu{i}_inst'])>=9*int(u[f'cpu{i}_inst']) for i in range(4))
            ok=ok and not(int(v['isp_loss']) or int(v['display_loss']))
            assert int(v['pass_unlimited'])==ok
            for lim in (20,40,80):assert int(v['pass'+str(lim)])==(ok and low<=lim)
            total+=int(v['pass40'])
        for k in ('slots','grants','npu0_tiles','npu1_tiles','npu0_requests','npu1_requests','isp_loss','display_loss','pass40','pass80','pass20'):
            assert v[k]==indep[c][k],(c,k)
    assert len(stable)==len(ctrl)==len(pools)==1
    print(len(cases),'cases,',len(cases)*400,'windows,',len(cases)*1600,'core and device balances OK; joint pass',total,'/',sum(x['mode']!='cpu-only' for x in cases.values()))
def check_comparisons(cases):
    index={(v['addr'],v['mode']):v for v in cases.values()}
    p=get('floors.csv');d=get('directions.csv')
    assert len(p)==len(d)==5
    for r in p:
        regs=[index[r['addr'],'fixed'+str(n)] for n in (28,36,40,42)]
        assert '|'.join(v['low_slices'] for v in regs)==r['low']
        assert next((v['initial_period'] for v in regs if v['pass40']=='1'),'NA')==r['min_tested_pass']
    for r in d:
        full,x,y,z=(index[r['addr'],m] for m in ('fixed40','one0','one1','alt'))
        assert r['choice']==full['choice'] and r['case']==full['case']
        assert r['low']=='|'.join(v['low_slices'] for v in (full,x,y,z))
        for key,col,s in [('cpu0_inst','ipc_winner',1),('low_slices','low_winner',-1)]:
            diff=s*(int(x[key])-int(y[key]))
            assert r[col]==('0' if diff>0 else '1' if diff<0 else 'tie')
    for r in get('gated_pairs.csv'):
        x,y=[int(index[r['addr'],r[k]]['npu_requests']) for k in ('left','right')]
        assert int(r['over1'])==(100*abs(x-y)>min(x,y))
    for r in get('coverage.csv'):
        g=[cases[t['case']] for t in get('roles.csv') if t['group']==r['part'] and t['mode']==r['role']]
        assert len(g)==5
        for k in ['cpu_pass','media_pass','pass20','pass40','pass80','pass_unlimited']:assert sum(int(v[k]) for v in g)==int(r[k])
    for r in get('compact.csv'):
        assert all((cases[r['case']][k] or 'NA')==v for k,v in r.items())
    print('Coverage, tested minima, gate choices and traffic pairing OK')
def workloads(meta):
    x=0x69da093c113d3b59;seq=list(range(65536));limit=2**64-1
    for i in range(65535,0,-1):
        x^=x<<13&limit;x^=x>>7;x^=x<<17&limit;j=x%(i+1)
        seq[i],seq[j]=seq[j],seq[i]
    chain=struct.pack('<65536I',*seq)
    observed=get('engineering/chain_proof.csv');assert len(observed)==3
    for e in observed:
        assert (R/'engineering'/e['package']).read_bytes()==chain and e['receipt_match']=='1'
    n=0
    for j,f in enumerate(('matrices.in.bin','matrices1.in.bin')):
        mat=struct.unpack('<768b',(R/'inputs'/f).read_bytes())
        ans=[]
        for off in (256,512):
            a=[sum(mat[off+16*r+k]*mat[16*k+c] for k in range(16)) for r in range(16) for c in range(16)]
            ans.append(struct.pack('<256i',*a))
        for m in meta.values():
            if m['kind']!='smoke':continue
            ring=(R/m['path']/f'ring{j}.bin').read_bytes();assert len(ring)==64*1026
            seen=set()
            for p in range(0,len(ring),1026):
                slot,tile=ring[p:p+2];assert tile==slot%2 and ans[tile]==ring[p+2:p+1026]
                seen.add(slot);n+=1
            assert seen==set(range(64))
    assert n==384
    print('Historical shuffle order and smoke outputs verified:',n,'slots',n*256,'signed INT32')
def main():
    integrity()
    roles=get('roles.csv');cases=bycase('summary.csv')
    seen=Counter(r['case'] for r in roles)
    assert len(roles)==50 and len(cases)==48 and set(seen)==set(cases)
    assert {k for k,n in seen.items() if n==2}=={'e75B512_512-cpu-only','e75B512_512-fixed40'}
    ledger=get('attempts.csv');meta={m['case']:m for m in ledger if m['selected']=='1'}
    eng=bycase('engineering/batch_engineering.csv')
    assert len(meta)==51 and sum(int(q['ring_slots_verified']) for q in eng.values())==384
    assert len(get('review/comparison.csv'))==48 and not any(int(e['diffs']) or e['missing'] for e in get('review/comparison.csv'))
    for c,m in meta.items():
        p=Path(m['path']);rc=load(p/'receipt.json')
        assert rc['exit']==0 and rc['archive']=='verified' and rc['case']==c
        for f,k in [('command.txt','command_sha256'),('config.ini','config_sha256')]:assert digest(p/f)[1]==m[k]
        assert eng[c]['pass_engineering']=='1'
        s=next(x for x in rc['raw'] if x['raw_file']=='stats.txt')
        assert s['raw_sha256']==m['stats_sha256'] and s['raw_bytes']==int(m['stats_bytes'])
    proof=bycase('engineering/raw_proof.csv');assert len(proof)==len(meta)
    for c,m in meta.items():
        assert proof[c]['pass_raw']=='1' and proof[c]['stats_sha256']==m['stats_sha256'] and proof[c]['command_sha256']==m['command_sha256']
    print('Receipts, hardware and role mapping OK',len(ledger),len(meta))
    workloads(meta)
    score(cases,meta,bycase('review/independent.csv'),bycase('low_masks.csv'))
    check_comparisons(cases)
    subprocess.run([sys.executable,'-B',str(R/'review/cross_vectors.py'),'--check'],cwd=R,check=True)
    print('SOC53B OFFLINE PASS')
if __name__=='__main__':main()
