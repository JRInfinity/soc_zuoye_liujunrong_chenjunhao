"""Read-only stand-alone SOC57F archive verification. Python 3.10+, no gem5 required."""
from pathlib import Path
import sys,os
sys.path.insert(0,str(Path(__file__).resolve().parent))
from offlineF import *

def canon(p):
    with open(p,encoding='utf8',newline='') as f:
        r=list(csv.reader(f))
    assert len(r)>0 and all(len(x)==len(r[0]) for x in r)
    g=io.StringIO(newline='')
    csv.writer(g,lineterminator='\n').writerows(r)
    buf=g.getvalue().encode('utf8')
    return r,hashlib.sha256(buf).hexdigest()
def transfer():
    names=set()
    for t in read('transfer/csv_fingerprints.csv'):
        name=t['file']
        assert name not in names
        names.add(name)
        file=Path('transfer')/name
        a,h=canon(file)
        assert (len(a)-1,len(a[0]),h)==(int(t['rows']),int(t['cols']),t['sha256'])
        out=[]
        for i in range(1,int(t['parts'])+1):
            part=file.with_name(file.stem+f'-part{i:02}.csv')
            b,_=canon(part)
            assert b[0]==a[0] and part.stat().st_size<10000
            out+=b[1:]
        assert out==a[1:]
    assert {'summary.csv','inputs.csv','widths.csv','phase.csv','paired.csv','coverage.csv','branches.csv','audit.csv'}<=names
    print('PASS compact CSVs and split reassembly',len(names),flush=True)

def certify():
    assert sys.version_info>=(3,10)
    regs=keyed('regress.csv');load=keyed('cases.csv')
    assert len(regs)==8 and len(load)==144
    assert set(regs).isdisjoint(load)
    held={};drivers=set()
    for p in load.values():
        role=p['role'];drivers.add(role)
        orig=held.setdefault(p['input'],{})
        assert role not in orig
        orig[role]=p
        assert p['base_case']==p['input']+'-U' and p['epoch_ms']=='30'
    assert len(held)==24 and drivers=={'U','F40','P40','P12','Zero20','Multi12'}
    for g in held.values():
        assert g.keys()==drivers
        for k in ['layout','program','seed_hex','hz','cpu2_bank','cpu2_program','cpu2_seed_hex','window_us','first1_us','first3_us']:
            assert len({p[k] for p in g.values()})==1
    for filename in ('regress.sha256','firmware.sha256','frozen.sha256'):hashed(filename)
    for item in read('inventory/support.csv'):assert sha(item['package'])==item['sha256']
    events=[];prev=b''
    for idx,line in enumerate(Path('order.jsonl').read_bytes().splitlines(keepends=True),1):
        row=json.loads(line)
        assert row['prev']==hashlib.sha256(prev).hexdigest() and row['seq']==idx
        events.append(row);prev=line
    for stage,p,rows in [('regression','regress.sha256',regs),('validation','frozen.sha256',load)]:
        a=[e for e in events if e['stage']==stage];seal,=[e for e in a if e['event']=='seal']
        assert seal['sha']==sha(p)
        checks=[e for e in a if e['event']=='checked']
        d=[e for e in a if e['event']=='dispatch']
        assert all(e['seq']>seal['seq'] for e in checks+d) and d and checks and {e['file'] for e in checks}=={p,'external.sha256','firmware.sha256'}
        assert all(sha(e['file'])==e['sha'] for e in checks)
        assert set(d[0]['cases'])==rows.keys()
        assert {e['case'] for e in a if e['event']=='done' and e['ok']}==rows.keys()
    assert next(e['seq'] for e in events if e['stage']=='regression' and e['event']=='complete' and not e['failed'])<next(e['seq'] for e in events if e['stage']=='validation' and e['event']=='seal')
    assert events[-1]['event']=='shadow_pass'
    inventory=list(read('inventory/attempts.csv'))
    jobs={x['case']:x['argv'] for f in ('planned.jsonl','regress.jsonl','shadow.json') for x in map(json.loads,open(f))}
    assert set(jobs)=={r['case'] for r in inventory if int(r['accepted'])}
    import shlex
    for r in inventory:
        d=Path(r['path']);q=json.loads((d/'receipt.json').read_text(encoding='utf-8'))
        assert sha(d/'receipt.json')==r['receipt'] and sha(d/'command.txt')==r['command_sha256']
        assert sha(d/'config.ini')==r['config_sha256'] and sha(d/'system_used.py')==r['code']
        cmd=jobs[r['case']][:]
        cmd[1]=cmd[1].replace('attempt-01',r['attempt'])
        assert cmd==q['argv']==shlex.split((d/'command.txt').read_text(encoding='utf8'))
        assert int(r['exit'])==q['exit'] and q['archive']=='verified'
        assert next(x['raw_sha256'] for x in q['raw'] if x['raw_file']=='stats.txt')==r['stats_sha256']
    assert all(int(r['diff'])==0 and int(r['windows'])==400 for r in read('tables/regression.csv'))
    assert all(r['main']==r['shadow'] for r in read('tables/shadow.csv'))
    print('PASS sealed originals, plan order, contracts, receipts',len(inventory))
def compare():
    s=keyed('tables/summary.csv');assert s.keys()==keyed('cases.csv').keys()
    m=keyed('tables/low_masks.csv')
    scores(s,m,['tables/windows.csv.gz'])
    for p in read('tables/paired.csv'):
        a=s[p['input']+'-'+p['ref']];b=s[p['input']+'-Multi12']
        assert int(p['d_low'])==int(b['low_slices'])-int(a['low_slices'])
        ok1,ok2=a['pass40']=='1',b['pass40']=='1'
        stat='both' if ok1 and ok2 else 'neither' if not ok1 and not ok2 else 'lost' if ok1 else 'gained'
        assert p['state']==stat
        if stat=='both':assert int(p['d_tiles'])==int(b['tiles'])-int(a['tiles'])
        else:assert p['d_tiles']==p['common_pct']=='NA'
    for p in read('tables/coverage.csv'):
        g=p['group'];a=[x for x in s.values() if x['role']==p['role'] and g in ('all',x['hz'],x['group'])]
        assert len(a)==int(p['n']) and all(sumint(a,f)==int(p[f]) for f in ['pass20','pass40','pass80','pass_unlimited','cpu_pass','media_pass'])
    for x in read('tables/transitions.csv'):
        if x['status']=='observed':
            a,b,c,d=[int(x[k]) for k in ['marker_ps','decision_ps','witness_ps','phase_end_ps']]
            assert a<=b<c<d and c-a==int(x['effect_lag_ps'])
    for x in read('tables/acceptance.csv'):
        assert x['errors']=='0' and sha(x['file'])==x['sha256']
    print('PASS common coverage, paired differences, event alignment and audit records')
def run():
    os.chdir(ROOT)
    index=Path('content.csv')
    if index.is_file():
        rows=list(read(index));paths=[v['path'] for v in rows]
        assert len(set(paths))==len(paths)
        for x in rows:
            p=Path(x['path'])
            assert not p.is_absolute() and '..' not in p.parts and p.is_file()
            assert int(x['bytes'])==p.stat().st_size and sha(p)==x['sha256'],p
        print('PASS package bytes and SHA256',len(rows),flush=True)
    import re
    links=0
    for doc in ['REPORT.md','README.md','PROCESS.md']:
        for dest in re.findall(r'\]\(([^)]+)\)',Path(doc).read_text(encoding='utf8')):
            p=Path(dest)
            assert not p.is_absolute() and '..' not in p.parts and p.is_file(),(doc,p)
            links+=1
    print('PASS local document links',links,flush=True)
    certify()
    compare()
    transfer()
    print('SOC57F PORTABLE PASS',flush=True)
if __name__=='__main__':run()
