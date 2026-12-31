"""Read-only, no packages, no gem5; run with Python 3.10+ (not -O)."""
from pathlib import Path
import hashlib,gzip,csv,sys,json,io
from fractions import Fraction as Q
from itertools import groupby
from collections import defaultdict
if not __debug__: raise RuntimeError('Disable -O to run assertions.')
root=Path(__file__).resolve().parent
def rows(name):
    p=root/name
    with (gzip.open if str(p).endswith('.gz') else open)(p,'rt',encoding='utf-8-sig',newline='') as f:
        yield from csv.DictReader(f)
def digest(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        while b:=f.read(1<<20):h.update(b)
    return h.hexdigest()
def validate():
    if (root/'content.csv').exists():
        entries=list(rows('content.csv'));seen=set()
        for z in entries:
            p=root/z['path']
            assert p.resolve().is_relative_to(root) and z['path'] not in seen
            assert p.stat().st_size==int(z['bytes']) and digest(p)==z['sha256'],p
            seen.add(z['path'])
        print('PASS payload SHA256',len(entries))
    import re
    for doc in ['README.md','REPORT.md','PROCESS.md']:
        for link in re.findall(r'\]\(([^)]+)\)',(root/doc).read_text(encoding='utf8')):
            assert (root/link).is_file(),(doc,link)
    print('PASS navigation')
    for name in ['protocol','firmware','mechanism']:
        for line in (root/(name+'.sha256')).read_text().splitlines():
            h,file=line.split(None,1)
            assert digest(root/file)==h,file
    if (root/'transfer/csv_fingerprints.csv').is_file():
        for e in rows('transfer/csv_fingerprints.csv'):
            dest=io.StringIO(newline='')
            with open(root/'transfer'/e['file'],newline='',encoding='utf8') as src:
                raw=list(csv.reader(src))
            assert int(e['rows'])==len(raw)-1 and {len(r) for r in raw}=={int(e['cols'])}
            parts=sorted((root/'transfer').glob(Path(e['file']).stem+'-part*.csv'))
            pieces=[raw[0]]
            for path in parts:
                with path.open(newline='',encoding='utf8') as f:tab=list(csv.reader(f))
                assert tab[0]==raw[0] and path.stat().st_size<11000
                pieces.extend(tab[1:])
            assert pieces==raw
            csv.writer(dest,lineterminator='\n').writerows(raw)
            assert hashlib.sha256(dest.getvalue().encode()).hexdigest()==e['sha256']
        print('PASS rejoined transfer CSV')
    for p in root.rglob('*.py'):
        if 'runs' in p.parts and p.name!='system_used.py':continue
        compile(p.read_bytes(),str(p),'exec')
    cal=list(rows('upstream/calibration.csv'))
    samples=list(rows('evidence/4.2M/probe_l1d_coarse.csv'))
    assert len(samples)==400 and len(cal)==4
    for i,z in enumerate(cal):
        for key,orig in [('targets','targets'),('wait','target_ticks'),('wait','native_miss_ticks')]:
            assert int(z[key])==sum(int(x[orig]) for x in samples if int(x['cpu'])==i)
    planned={r['case']:r for r in rows('cases.csv')}
    summary={r['case']:r for r in rows('tables/summary.csv')}
    masks={r['case']:r['low_mask'] for r in rows('tables/low_masks.csv')}
    launches=[r for r in rows('tables/attempts.csv') if r['selected']=='1']
    assert len(launches)==len(planned)==80 and set(planned)==set(summary)==set(masks)=={r['case'] for r in launches}
    acks={r['case']:r for r in rows('review/final/raw_receipts.csv')}
    for r in launches:
        a=acks[r['case']];p=root/r['path']
        assert r['exit']=='0' and a['stats_sha256']==r['stats_sha256'] and a['command_sha256']==r['command_sha256']==digest(p/'command.txt')
        assert digest(p/'system_used.py')==digest(root/('system_direction.py' if planned[r['case']]['phase']=='regress' else 'system_activity.py'))
        rec=json.loads((p/'receipt.json').read_text())
        raw=[v for v in rec['raw'] if v['raw_file']=='stats.txt'][0]
        assert raw['raw_sha256']==a['stats_sha256'] and raw['raw_bytes']==int(r['stats_bytes'])
    regression=list(rows('review/final/regression.csv'))
    assert len(regression)==30 and all(int(z['mismatches'])==0 for z in regression)
    state=next(rows('review/final/status.csv'))
    assert [int(state[f]) for f in ['roles','windows','historical_references','mismatches','errors']]==[80,32000,30,0,0]
    seq=[json.loads(s) for s in (root/'order.jsonl').read_text().splitlines()]
    assert [e['seq'] for e in seq]==list(range(1,len(seq)+1))
    proof=json.loads((root/'regress.pass').read_text())
    seal=json.loads((root/'mechanism.lock.json').read_text())
    assert seal['sha256']==digest(root/'mechanism.sha256')
    assert next(e['seq'] for e in seq if e['stage']=='mechanism' and e['event']=='dispatch')>proof['seq_before']>seal['last_regression_event']
    assert set(planned)=={e['case'] for e in seq if e['event']=='done' and e['ok']}
    print('PASS calibration, raw receipt anchors and plan',len(planned))
    count=0;u={};compare={}
    for name,chunk in groupby(rows('windows.csv.gz'),lambda x:x['case']):
        w=list(chunk);s=summary[name]
        base=s['base_case'];role=s['role']
        assert len(w)==400
        if role=='U':u[base]=w
        v=u[base]
        recent=[];mask='';gate=0;gate_total=width=exposure=0
        def val(r,k):return int(r[k])
        for k,(r,b) in enumerate(zip(w,v,strict=True),1):
            assert int(r['slice'])==k and int(r['gate'])==gate and r['base_case']==base
            gate_total+=gate
            assert val(r,'width')==width
            exposure+=width*5
            assert int(r['begin_tick'])==30_000_000_000+(k-1)*100_000_000
            assert int(r['end_tick'])-int(r['begin_tick'])==100_000_000
            vec=[list(map(int,r[f'bank{i}'].split('|'))) for i in range(6)]
            assert all(len(t)==16 and min(t)>=0 for t in vec)
            recent=(recent+[vec])[-5:]
            rs=[];flag=0
            for i in range(4):
                inst=f'cpu{i}_inst';cycles=f'cpu{i}_cycles'
                assert r['base_'+inst]==b[inst] and r['base_'+cycles]==b[cycles]
                assert val(r,cycles)==val(b,cycles)==100000
                if 10*val(r,inst)*val(b,cycles)<9*val(b,inst)*val(r,cycles):flag|=1<<i
                h=val(r,f'cpu{i}_targets')
                assert h==val(r,f'targets{i}') and val(r,f'reads{i}')==sum(vec[i])
                assert r[f'M{i}']==(str(Q(1000*sum(vec[i]),val(r,inst))) if val(r,inst) else 'NA')
                if h>=32:
                    rs.append(Q(val(r,f'cpu{i}_target_ticks')*val(cal[i],'targets'),h*val(cal[i],'wait')))
                assert r[f'S{i}']==(str(rs[-1]) if h>=32 else 'NA')
            assert r['S']==str(max(rs,default='NA'))
            assert flag==int(r['mask'],16)
            mask+=r['mask']
            p=None
            if k>=5:
                cnt=[[sum(t) for t in zip(*(v[i] for v in recent))] for i in range(6)]
                if min(sum(a) for a in cnt[4:])>=32:
                    p=max((Q(sum(a*b for a,b in zip(t,n)),sum(t)*sum(n)) for t in cnt[:4] if sum(t)>=32 for n in cnt[4:]),default=None)
            assert r['P']==(str(p) if p!=None else 'NA')
            if k<400:
                high=[];low=[];heavy=[]
                if p is not None:
                    for i,t in enumerate(cnt[:4]):
                        if sum(t)<32:continue
                        if all(sum(a*b for a,b in zip(t,n))*20<=17*sum(t)*sum(n) for n in cnt[4:]):continue
                        high.append(i)
                        x=sum(vec[i]);y=val(r,f'targets{i}');ins=val(r,f'cpu{i}_inst')
                        if ins>0:
                            if min(x,y)>=32 and x<800 and y<1024 and Q(1000*x,ins)<=24 or x+y==0:low.append(i)
                            if x>=1024 or (x>=256 and y>=1536):heavy.append(i)
                    width=0
                    if high and role not in ('U','F40'):
                        width={'P8':8,'P12':12}.get(role,4)
                        if high==low and role in ('Relax','Joint'):width=0
                        if heavy and role in ('Boost','Joint'):width=12
                for key,m in zip(('matched','quiet','dense'),(high,low,heavy)):
                    assert val(w[k],key)==sum(1<<i for i in m)
                gate=int(bool(width))
            assert val(r,'slots')==(0 if role=='U' else 2500)==val(r,'grants')+val(r,'natural_idle')+val(r,'blocked')
            assert val(r,'grants')==sum(val(r,x) for x in ['npu0','npu1','isp','display'])
            assert val(r,'blocked')==val(r,'blocked0')+val(r,'blocked1')
            for i in range(4):
                z='device'+str(i)+'_'
                assert val(r,z+'new')-val(r,z+'accept')==val(r,z+'retained_delta')
                assert val(r,z+'accept')-val(r,z+'response')==val(r,z+'inflight_delta')
        assert exposure==val(s,'mask0_us')+val(s,'mask1_us')
        assert mask==masks[name] and gate_total==int(s['gate_windows'])
        assert len(mask)-mask.count('0')==int(s['low_slices'])
        ok=True
        for i in range(4):
            key=f'cpu{i}_inst'
            assert sum(val(r,key) for r in w)==val(s,key)
            ratio=Q(val(s,key),val(summary[base],key))
            ok &= 10*ratio>=9
            assert float(s[f'cpu{i}_ratio'])==float(ratio)
        for i in range(2):
            t=sum(val(r,'tiles'+str(i)) for r in w)
            assert t==val(s,f'npu{i}_tiles')
            assert val(s,f'npu{i}_requests')==20*t+val(s,f'npu{i}_unfinished_delta')
        for key in ['grants','slots','isp_loss','display_loss']:
            assert val(s,key)==sum(val(r,key) for r in w)
        if role!='U':
            assert (ok and not val(s,'isp_loss') and not val(s,'display_loss') and val(s,'low_slices')<=40)==bool(int(s['pass40']))
        if role=='F40':compare[name]=w
        count+=1
    assert count==80
    print('PASS 80 fresh runs, 32000 windows, 128000 core comparisons, P/M/S, decisions, credits, integer IPC, scoring')
    for z in rows('tables/pairs_full.csv'):
        x,y=[summary[z['input']+'-'+z[k]] for k in ('reference','candidate')]
        assert int(z['low_diff'])==int(y['low_slices'])-int(x['low_slices'])
        common=x['pass40']==y['pass40']=='1'
        assert (z['overlap']=='both')==common
        assert z['common_tile_diff']==(str(int(y['tiles'])-int(x['tiles'])) if common else 'NA')
    for z in rows('tables/coverage.csv'):
        for k in ['pass40','pass20','pass80','pass_unlimited']:
            assert int(z[k])==sum(int(x[k]) for x in summary.values() if z['role']==x['role'])
    print('PASS matched comparison restrictions and coverage')
if __name__=='__main__':validate()
