"""Portable SOC55 verifier. No simulator, no access to absolute project paths, no writes."""
from pathlib import Path
import io,csv,sys,gzip,hashlib,json,itertools,struct,collections
from fractions import Fraction as Q
from decimal import Decimal
R=Path(__file__).resolve().parent
US=10**6;BASE=30_000*US
def sha(p):
    h=hashlib.sha256();n=0
    with p.open('rb') as f:
        for b in iter(lambda:f.read(2**20),b''):h.update(b);n+=len(b)
    return n,h.hexdigest()
def rows(p,sep=','):
    with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f,delimiter=sep))
def js(p):return json.loads(p.read_text(encoding='utf8'))
def lines(p):
    path=p if p.is_file() else Path(str(p)+'.gz')
    with (gzip.open(path,'rt',encoding='utf8') if path.suffix=='.gz' else path.open(encoding='utf8')) as f:return [json.loads(s) for s in f]
def verify_files():
    entries=rows(R/'catalog.csv')
    assert len(set(r['path'] for r in entries))==len(entries)
    for item in entries:
        p=(R/item['path']).resolve()
        assert p.is_relative_to(R) and sha(p)==(int(item['bytes']),item['sha256']),item
    print('catalog',len(entries),'files checked')
def calibration():
    s=rows(R/'upstream/calibration_raw.csv');a=[]
    assert len(s)==400
    for i,r in enumerate(rows(R/'upstream/calibration.csv')):
        x=[z for z in s if int(z['cpu'])==i];assert len(x)==100
        t,w=[sum(int(z[k]) for z in x) for k in ['targets','target_ticks']]
        assert t==int(r['targets']) and w==int(r['wait'])
        a.append(Q(w,t))
    return a
def digest_csv(p):
    with p.open(encoding='utf-8-sig',newline='') as f: data=list(csv.reader(f))
    assert all(len(x)==len(data[0]) for x in data)
    buf=io.StringIO(newline='');csv.writer(buf,lineterminator='\n').writerows(data)
    return (len(data)-1,len(data[0]),hashlib.sha256(buf.getvalue().encode('utf8')).hexdigest())
def check_maps(info):
    c=info['scenario'];layout=js(R/info['run']/'mapping.json')
    assert layout['cached'] and layout['cpu_va']==0x60000000
    h=layout['cpu_pages'];a,b=layout['npu_pages']
    assert (len(h),len(a),len(b))==(2048,17,17)
    assert len(set(h+a+b))==2082 and all(p%4096==0 and p//65536%2==0 for p in h+a+b)
    for i,v in enumerate((a,b)):assert all(p//8192%8==i for p in v)
    states=c.split('-')[1:];states=states*2 if len(states)==1 else states
    sets=[]
    for k,s in enumerate(states):
        p=h[1024*k:1024*(k+1)]
        assert [x//8192%8 for x in p]==[i//2%2 if s=='B' else int(s[-1]) for i in range(1024)]
        sets.append({x//131072 for x in p})
    assert len(sets[0]|sets[1]|{x//131072 for x in a+b})==1058
def vector(s,names):
    result=[[0]*16 for _ in range(6)]
    for r,w,j,b,n in s['banks']:
        who=names[r];k=int(who[3])
        if who.startswith('npu'):k+=4
        else:assert who.endswith('.data') and not w
        result[k][8*j+b]+=n
    return result
def sub(a,b):return [x-y for x,y in zip(a,b,strict=True)]
def diff(a,b):return [sub(x,y) for x,y in zip(a,b,strict=True)]
def queue(p,i):
    if i<2:
        n=p['npu'][i];return n[5],n[6]+n[7],n[8]+n[9],n[0],n[1],n[10],n[11]
    n=p['stream'][i-2]
    assert all(n[t]%64==0 for t in (5,6,11,12))
    return n[13],n[5]//64,n[6]//64,n[11]//64,n[12]//64,n[14],n[15]
def rel(x):return BASE+int(Decimal(x)*US) if x!='' else None
def long_low(seq):return max([sum(1 for _ in g) for val,g in itertools.groupby(seq) if val]+[0])
def verify(folder=R):
    complete=folder==R;cal=calibration()
    group=rows(folder/'summary.csv')
    if complete:
        assert len(group)==61 and len(set(x['case'] for x in group))==61
        assert collections.Counter(r['scenario'][0] for r in group)=={'C':9,'M':28,'H':14,'T':10}
        assert sum(x['role']=='U' for x in group)==11
        for r in rows(R/'transfer/csv_fingerprints.csv'):
            assert digest_csv(R/'transfer'/r['file'])==(int(r['rows']),int(r['cols']),r['sha256'])
    lookup={r['case']:r for r in group}
    masks={r['case']:r['low_mask'] for r in rows(folder/'low_masks.csv')}
    events=rows(folder/'transitions.csv');nt=0;total_gate=0;total_pulse=0
    def raw(x):return lines(R/'analysis'/x['case']/Path(x['run']).name/'observed.jsonl.gz')
    baseline={}
    for r in group:
        case=r['case'];u=r['base_case'];role=r['role'];path=R/r['run']
        assert u==r['scenario']+'-U'
        if u not in baseline:baseline[u]=raw(lookup[u])
        U=baseline[u];x=raw(r)
        assert len(x)==len(U)==401 and js(path/'receipt.json')['exit']==0
        assert sha(path/'mapping.json')==sha(R/lookup[u]['run']/'mapping.json')
        check_maps(r)
        ctl=rows(R/'analysis'/case/path.name/'execution.csv')
        schema=js(path/'probe_schema.json')['requestors']
        counts=[vector(o,schema) for o in x]
        obs=lines(path/'bank_decisions.jsonl')
        assert len(obs)==395
        scheme=role=='RR40'
        used=[];scheduled=[];m=[];gate=[];slots=0
        credit=rows(R/'analysis'/case/path.name/'credits.csv')
        marks=[z for z in events if z['case']==case]
        for j in range(1,401):
            s,t=x[j-1],x[j]
            a=ctl[j-1]
            assert t['tick']==BASE+100*US*j==U[j]['tick'] and s['tick']==U[j-1]['tick']
            d=diff(t['cpu'],s['cpu']);ref=diff(U[j]['cpu'],U[j-1]['cpu'])
            lab=sum(1<<i for i,((mi,cy,*_), (bi,bc,*_)) in enumerate(zip(d,ref)) if 10*mi*bc<9*bi*cy)
            m.append(format(lab,'x'))
            slow=False
            if j>=6:
                v=diff(counts[j-1],counts[j-6])
                scores=[Q(sum(o*q for o,q in zip(l,n)),sum(l)*sum(n)) for l in v[:4] for n in v[4:] if min(sum(l),sum(v[4]),sum(v[5]))>=32]
                best=max(scores,default=None)
                wait=diff(s['cpu'],x[j-2]['cpu'])
                hi=max([Q(y[3],y[2])/cal[i] for i,y in enumerate(wait) if y[2]>=32],default=None)
                l=obs[j-6]
                assert v==l['vectors'] and int(l['j'])==j and l['observations']==[z[2:4] for z in wait]
                for key,value in (('P',best),('S',hi)):
                    assert l[key]==a[key]==('' if value is None else str(value)),(case,j,key)
                if best!=None and (role in ('P40','PS40') or (role=='Once40' and j==6)):scheme=best>Q(17,20)
                if role=='PS40' and hi!=None and hi>Q(28,25) and len(used)<40 and (not used or (j-used[-1]>=5 and (used[-1]-6)//10<(j-6)//10)):
                    slow=True;used.append(j)
            period=(42 if role=='F42' else 24 if role=='U' else 40)+slow
            assert int(a['gate'])==scheme and int(a['pulse'])==slow and int(a['period'])==period
            assert s['after_period']==period and s['after']==[(1<<((j-1)%2)) if scheme else 0,0]
            g=sub(t['gate'],s['gate']);nxt=s['gate'][4]
            n=1+(t['tick']-nxt)//(period*1000) if nxt else 0
            assert t['gate'][4]==nxt+period*1000*n and n==g[6]==g[7]+g[8]+g[9]
            assert g[7]==sum(g[18:22]) and g[9]==sum(g[14:16]) and not any(g[16:18]) and g[12:14]==g[20:22]
            assert scheme or not g[9]
            for i in range(4):
                new,ack,ret,flight,pending,reject,retry=sub(queue(t,i),queue(s,i))
                assert new==g[18+i] and new-ack==pending==reject-retry and ack-ret==flight,(case,j,i)
                if i<2:
                    ct=credit[2*(j-1)+i];tiles=t['npu'][i][2]-s['npu'][i][2]
                    assert new==int(ct['issued'])==20*tiles+int(ct['uncompleted_credit_delta'])
            gate.append(int(scheme));slots+=n
        assert ''.join(m)==masks[case] and slots==int(r['slots'])
        low=[z!='0' for z in m]
        nr=sum(low)
        assert nr==int(r['low_slices']) and long_low(low)==int(r['longest_low_slices'])
        assert sum(gate)==int(r['gate_windows']) and len(used)==int(r['pulses'])
        total_gate+=sum(gate);total_pulse+=len(used)
        valid=True
        for i,(a,b) in enumerate(zip(diff(x[-1]['cpu'],x[0]['cpu']),diff(U[-1]['cpu'],U[0]['cpu']))):
            assert a[1]==b[1]==40000000
            v=Q(a[0]*b[1],a[1]*b[0])
            assert float(v)==float(r[f'cpu{i}_ratio'])
            valid &= v>=Q(9,10)
        for i,k in enumerate(['isp','display']):
            dr=sub(x[-1]['stream'][i],x[0]['stream'][i])
            assert dr[3+i]==int(r[k+'_loss']) and dr[0]==int(r[k+'_due'])
            valid &= not dr[3+i]
            assert x[-1]['npu'][i][2]-x[0]['npu'][i][2]==int(r[f'npu{i}_tiles'])
        if role!='U':
            for threshold in (20,40,80):assert int(valid and nr<=threshold)==int(r['pass'+str(threshold)])
        assert len(marks)==2
        actual=rows(path/'chain.tsv','\t')
        for i,b in enumerate(marks):
            start=rel(b['t0_us']);stop=rel(marks[1]['t0_us']) if i==0 else x[-1]['tick']
            assert start==int(actual[i]['actual_tick']) and start>=int(actual[i]['target_tick']) and start<int(b['first_select'])<stop
            subidx=[j for j in range(400) if start<x[j+1]['tick']<=stop]
            ll=[j for j in subidx if low[j]]
            end=next((x[j+1]['tick'] for j in subidx if ll and j>=ll[0]+3 and not any(low[j-2:j+1])),None)
            assert rel(b['t3_us'])==end and int(b['phase_low'])==len(ll)
            if b['t1_us']:
                z=rel(b['t1_us']);idx=(z-BASE)//(100*US)
                assert start<=z<stop and gate[idx]!=gate[idx-1] and gate[idx]==int(b['to_state']!='B')
                if b['t2_us']:
                    filename='first_block' if gate[idx] else 'first_release'
                    tick=rel(b['t2_us'])
                    assert z<tick<stop
                    _,before,after=next(a for a in lines(path/(filename+'.jsonl')) if a[2][0]==tick)
                    who=((tick-BASE-1)//(20*US))%2
                    assert after[6]-before[6]==1 and before[4]==tick and after[(14 if gate[idx] else 18)+who]-before[(14 if gate[idx] else 18)+who]==1
            nt+=1
    for p in rows(folder/'pairs.csv'):
        a,b=(lookup[p['scenario']+'-'+p[k]] for k in ('left','right'))
        assert bool(p['gain_pct'])==(a['pass40']==b['pass40']=='1')
        assert int(p['delta_tiles'])==int(a['tiles'])-int(b['tiles'])
    print('verified',len(group),'runs',len(group)*400,'windows',len(group)*395,'decision points',nt,'markers',total_gate,'gated windows',total_pulse,'slow windows')
if __name__=='__main__':verify(R/'interim'/sys.argv[1] if len(sys.argv)>1 else R)
