"""Portable read-only integer audit of SOC54B (3.10+, Python standard library, no gem5 or old paths)."""
from pathlib import Path
import json,gzip,io,csv,hashlib,math
from fractions import Fraction as F
from collections import Counter
import sys
sys.dont_write_bytecode=True
from pick_points import WHITE, select
R=Path(__file__).resolve().parent
def sha(p,reader=open):
    h=hashlib.sha256();n=0
    with reader(p,'rb') as f:
        for buf in iter(lambda:f.read(1048576),b''):
            n+=len(buf);h.update(buf)
    return n,h.hexdigest()
def read(p,sep=','):
    with (R/p).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f,delimiter=sep))
def keys(p,k='case'):return {r[k]:r for r in read(p)}
def digest_csv(p):
    with p.open(encoding='utf-8-sig',newline='') as f:t=list(csv.reader(f))
    assert all(len(x)==len(t[0]) for x in t)
    b=io.StringIO(newline='')
    csv.writer(b,lineterminator='\n').writerows(t)
    return len(t)-1,len(t[0]),hashlib.sha256(b.getvalue().encode()).hexdigest()
def verify_files():
    mf=R/'manifest.csv'
    if mf.exists():
        catalog=read(mf)
        assert len(catalog)==len(set(r['path'] for r in catalog))
        for r in catalog:
            p=R/r['path']; assert p.resolve().is_relative_to(R)
            assert sha(p)==(int(r['bytes']),r['sha256']),p
        assert set(p.relative_to(R).as_posix() for p in R.rglob('*') if p.is_file() and p!=mf)=={r['path'] for r in catalog}
        print('File inventory PASS',len(catalog),sha(mf)[1])
    if (R/'transfer/fingerprints.csv').exists():
        for r in read('transfer/fingerprints.csv'):
            f=R/'transfer'/r['file']
            assert digest_csv(f)==(int(r['rows']),int(r['cols']),r['sha256'])
            parts=sorted(f.parent.glob(f.stem+'-part*.csv'))
            assert parts and sum((read(x) for x in parts),[])==read(f)
            assert max(x.stat().st_size for x in parts)<12000
    for spec in ['PROTOCOL.sha256','selectors.sha256','approved.sha256']:
        for s in (R/spec).read_text().splitlines():
            h,n=s.split('  ',1);assert sha(R/n)[1]==h,n
    for s in (R/'frozen_inputs.sha256').read_text().splitlines():
        h,n=s.split('  ',1)
        if not n.startswith('/'):assert sha(R/n)[1]==h,n
def raw():
    count=0
    for r in read('raw_files.csv'):
        p=R/r['path'];assert sha(p)==(int(r['bytes']),r['sha256']),p
        assert sha(p,gzip.open if r['codec']=='gzip' else open)==(int(r['raw_bytes']),r['raw_sha256']),p
        count+=1
    print('Raw file and plain stream digest PASS',count)
def eventlog(folder,stem):
    p=folder/(stem+'.jsonl')
    op=open
    if not p.exists():op=gzip.open;p=p.with_suffix('.jsonl.gz')
    with op(p,'rt',encoding='utf-8') as f:return [json.loads(x) for x in f]
def integers(c):
    out=R/'analysis'/c['case']/Path(c['run']).name
    return [{k:int(z) for k,z in r.items()} for r in read(out/'segments_100us.csv')]
def norm(s,u,c):
    return F(sum(r['cpu%d_inst'%c] for r in s)*sum(r['cpu%d_cycles'%c] for r in u),
             sum(r['cpu%d_inst'%c] for r in u)*sum(r['cpu%d_cycles'%c] for r in s))
def numeric(a,b):
    assert math.isclose(float(a),float(b),rel_tol=1e-12,abs_tol=1e-12),(a,b)
def verify():
    rawc=read('upstream/calibration_raw.csv')
    cal=[]
    for i in range(4):
        per=[r for r in rawc if r['cpu']==str(i)]
        assert len(per)==100
        cal.append(F(sum(int(r['target_ticks']) for r in per),sum(int(r['targets']) for r in per)))
        assert all(r['native_miss_ticks']==r['target_ticks'] for r in per)
    wl=read('white.csv')
    assert len(wl)==1600 and list(wl[0])==WHITE
    frozen=read('selection.csv')
    assert [{k:str(v) for k,v in r.items()} for r in select(wl)]==frozen and len(frozen)==24
    masks=keys('low_masks.csv');summ=keys('summary.csv')
    assert len(summ)==56 and set(summ)==set(masks)
    receipts=read('attempts.csv')
    sel={r['case']:r for r in receipts if int(r['selected'])}
    assert len(sel)==58 and all(r['exit']=='0' for r in sel.values())
    for name,r in sel.items():
        run=R/r['path'];assert sha(run/'command.txt')[1]==r['command_sha256']
        log=json.loads((run/'receipt.json').read_text())
        assert log['exit']==0 and log['case']==name and log['archive']=='verified'
        src=next(x for x in log['raw'] if x['raw_file']=='stats.txt')
        assert src['raw_sha256']==r['stats_sha256'] and src['raw_bytes']==int(r['stats_bytes'])
        assert sha(run/'config.ini')[1]==r['config_sha256']
    ix={}
    for p in frozen:
        for leg,key in [('signal','k'),('control','m')]:
            c=p[leg];x=int(p[key]);a=p['input']
            assert c not in ix and (a,x) not in ix.values()
            ix[c]=(a,x)
    assert len(ix)==48
    outcomes={(r['case'],r['span']):r for r in read('effects.csv')}
    pairs={(r['pair'],r['span']):r for r in read('pairs_all.csv')}
    assert len(outcomes)==192 and len(pairs)==96
    events=keys('actions.csv')
    for inp,T in [('e75O',25),('e75OS500',25),('e75SDn',33),('e75HDn',40)]:
        cases=[a for a in summ.values() if a['input']==inp];assert len(cases)==14
        fixed=summ[inp+'-hold'];ref=summ[inp+'-cpu-only'];u=integers(ref);h=integers(fixed)
        hm=masks[fixed['case']]['low_mask']
        w=[r for r in wl if r['input']==inp];last=0
        marks=read(R/fixed['run']/'switches.tsv','\t')
        for i,r in enumerate(h):
            a=w[i]
            sq={j:F(r[f'cpu{j}_target_ticks'],r[f'cpu{j}_targets'])/cal[j] for j in range(4) if r[f'cpu{j}_targets']>=32}
            assert int(a['valid'])==sum(1<<j for j in sq)
            if sq:
                m=max(sq,key=sq.get);S=sq[m]
                assert str(m)==a['leader'] and S==F(int(a['num']),int(a['den']))
                ll='H' if 25*S>28 else 'L' if 20*S<21 else 'M'
            else:ll='X'
            last=last+1 if ll=='L' else 0
            assert a['level']==ll and int(a['streak'])==last
            q='low' if last>1 else 'high' if ll=='H' else 'neutral' if ll=='M' else '-'
            assert a['qual']==q and int(a['head'])==int(not i or q!=w[i-1]['qual'])
            for j in '13':
                mv=[z for z in marks if z['cpu']==j and int(z['actual_tick'])<=r['end_tick']]
                assert a['state'+j]==mv[-1]['state'] and int(a['age'+j])==r['end_tick']-int(mv[-1]['actual_tick'])
                assert int(a['changed'+j])==int(any(int(z['phase_index']) and r['begin_tick']<int(z['actual_tick']) for z in mv))
        for c in cases:
            name=c['case'];k=int(c['k']);delta=int(c['delta']);base=c['mode']=='cpu-only'
            assert c['base_case']==ref['case'] and c['run']==sel[name]['path']
            assert sha(R/c['run']/'mapping.json')==sha(R/ref['run']/'mapping.json')
            s=integers(c);assert len(s)==400
            ed=eventlog(R/c['run'],'edges')
            op=dict(eventlog(R/c['run'],'openings'))
            assert len(ed)==401 and len(op)==400
            flags=''
            for j,r in enumerate(s,1):
                assert all(100000==r[f'cpu{i}_cycles'] for i in range(4))
                flags+=format(sum(1<<i for i in range(4) if norm([r],[u[j-1]],i)<F(9,10)),'x')
                g=ed[j-1][1];aft=ed[j][1]
                assert g[0]==r['begin_tick']==25000000000+(j-1)*100000000 and aft[0]==r['end_tick']
                assert not g[1] and not g[2] and not r['gate_idle']
                n=r['dma_budget.slots'];gr=r['dma_budget.grants']
                assert n==gr+r['natural_idle']==aft[6]-g[6] and gr==aft[7]-g[7]
                if base:assert n==0 and not op[j]
                else:
                    p=T+(delta if j==k+1 else 0)
                    assert aft[5]==p==ed[j-1][-1] and g[4]>g[0]
                    assert n==1+(aft[0]-g[4])//(p*1000) and g[4]+n*p*1000==aft[4]
                    assert len(op[j])>=4 and all(x[:3]==[g[4]+a*p*1000,g[4]+(a+1)*p*1000,p] for a,x in enumerate(op[j]))
                assert gr==sum(r[f'device{i}_new'] for i in range(4))
                for i in range(4):
                    d='device%d_'%i
                    assert r[d+'new']==r[d+'accept']+r[d+'retained_delta']
                    assert r[d+'accept']==r[d+'response']+r[d+'inflight_delta']
                    assert r[d+'rejected']-r[d+'retry']==r[d+'retained_delta']
                    assert r[d+'new']==aft[18+i]-g[18+i]
            assert flags==masks[name]['low_mask'] and 400-flags.count('0')==int(c['low_slices'])
            ratios=[norm(s,u,i) for i in range(4)]
            for i in range(4):
                numeric(ratios[i],c[f'cpu{i}_ratio'])
                assert sum(x[f'cpu{i}_inst'] for x in s)==int(c[f'cpu{i}_inst'])
            for i in range(2):
                assert sum(x[f'npu{i}.completedTiles'] for x in s)==int(c[f'npu{i}_tiles'])
                assert sum(x[f'device{i}_new'] for x in s)==20*int(c[f'npu{i}_tiles'])+int(c[f'npu{i}_unfinished_delta'])
            lost=sum(r['stream0.overflowLines']+r['stream1.underflowLines'] for r in s)
            assert lost==int(c['isp_loss'])+int(c['display_loss'])
            if base:continue
            assert int(c['pass40'])==int(min(ratios)>=F(9,10) and lost==0 and flags.count('0')>=360)
            if not k:continue
            assert ix[name]==(inp,k) and s[:k]==h[:k] and abs(delta)==1
            assert int(events[name]['diff_slot_ps'])-int(events[name]['hold_slot_ps'])==1000*delta
            for span,skip,width in [('1',0,1),('3',0,3),('5',0,5),('2-5',1,5)]:
                row=outcomes[name,span]
                sl=slice(k+skip,k+width)
                new=flags[sl];old=hm[sl]
                assert int(row['d_low'])==old.count('0')-new.count('0')
                assert int(row['added'])==sum(x=='0' and y!='0' for x,y in zip(old,new))
                for key,fields in [('slots',['dma_budget.slots']),('t0',['npu0.completedTiles']),('t1',['npu1.completedTiles']),('npu_grants',['device0_new','device1_new'])]:
                    assert sum(x[t]-y[t] for x,y in zip(s[sl],h[sl]) for t in fields)==int(row['d_'+key])
                assert int(row['d_tiles'])==int(row['d_t0'])+int(row['d_t1'])
                hs=[norm(h[sl],u[sl],i) for i in range(4)]
                ps=[norm(s[sl],u[sl],i) for i in range(4)]
                numeric(100*(min(ps)-min(hs)),row['d_worst_pp'])
                for i in range(4):numeric(100*(ps[i]-hs[i]),row[f'd_cpu{i}_pp'])
    for p in frozen:
        for span in ('1','3','5','2-5'):
            r=pairs[p['pair'],span]
            for fld in ('low','tiles','slots','npu_grants','t0','t1'):
                assert int(r['diff_'+fld])==int(outcomes[p['signal'],span]['d_'+fld])-int(outcomes[p['control'],span]['d_'+fld])
    print('PASS calibration, 8 baselines, 24 matches, 48 actions, 22400 windows, 192 effects, 96 paired contrasts')
if __name__=='__main__':
    if not __debug__:raise RuntimeError('do not use python -O')
    verify_files()
    verify()
    if '--raw' in sys.argv:raw()
