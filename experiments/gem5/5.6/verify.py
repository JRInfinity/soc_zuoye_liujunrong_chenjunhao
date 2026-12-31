#!/usr/bin/env python3
"""SOC56 read-only archive check. Standard-library Python >=3.10, no simulation."""
import hashlib,sys,subprocess,os,json,csv,gzip,io,math,re,struct
from fractions import Fraction
from collections import Counter,defaultdict
from pathlib import Path
R=Path(__file__).resolve().parent
def rows(p):
    with (R/p).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def h(path):
    a=hashlib.sha256()
    with path.open('rb') as fp:
        for b in iter(lambda:fp.read(1048576),b''):a.update(b)
    return a.hexdigest()
def check_catalog():
    p=R/'catalog.csv'
    if not p.is_file():
        assert (R/'runs').is_dir() and (R/'logs').is_dir() and (R/'PROTOCOL.md').exists()
        print('Original working directory: payload hash checks run after unpacking')
        return
    items=rows('catalog.csv')
    files={r['path'] for r in items}
    assert len(files)==len(items) and 'verify.py' in files
    for r in items:
        q=R/r['path'];assert q.resolve().is_relative_to(R) and q.is_file() and q.stat().st_size==int(r['bytes']) and h(q)==r['sha256'],q
    expected={p.relative_to(R).as_posix() for p in R.rglob('*') if p.is_file() and p.name!='catalog.csv' and '__pycache__' not in p.parts}
    assert expected==files,(expected-files,files-expected)
    links=0
    for doc in ['README.md','REPORT.md','PROCESS.md']:
        for target in re.findall(r'\]\(([^)#]+)\)',(R/doc).read_text(encoding='utf-8')):
            assert (R/target).exists() and (R/target).resolve().is_relative_to(R),(doc,target)
            links+=1
    assert links>10
    print('PASS payload files',len(files),'navigation targets',links,'catalog',h(p))
def transport(d='.'):
    parent=R/d
    records={r['case']:r for r in rows(parent/'summary.csv')}
    check={r['case']:r for r in rows(parent/'raw_proof.csv')}
    assert set(check)==set(records)
    count=0;snap={};gap=0
    with gzip.open(parent/'transport.csv.gz','rt',encoding='utf-8',newline='') as fs:
        for row in csv.DictReader(fs):
            name=row['case'];r=records[name];q=check[name]
            v=lambda k:int(row[k])
            j=v('slice');period=v('period')
            if j==1:
                assert name not in snap
                snap[name]=0;tots=Counter();old=[None,None];oldret=[None,None];oldfly=[None,None]
                due=0 if r['role']=='U' else int(r['epoch_ms'])*10**9+(period-50000%period)*1000
            assert j==snap[name]+1<=400
            snap[name]+=1;count+=1
            a=v('begin_tick');b=v('end_tick')
            assert a==int(r['epoch_ms'])*10**9+100000000*(j-1)==v('decision_tick') and b-a==100000000
            assert v('kept_slot')==due and (due==0 or a<due<=b)
            n=0 if not due else 1+(b-due)//(1000*period)
            due+=n*period*1000
            assert (not due and not row['next_slot']) or due==v('next_slot')
            assert n==v('slots')==v('grants')+v('natural_idle')+v('gate_idle')
            assert v('gate_idle')==v('blocked0')+v('blocked1') and v('borrowed0')==v('borrowed1')==0
            assert not v('gate_idle') or v('gate_on')
            issued=0
            for i,src in enumerate(('npu0','npu1','isp','display')):
                x=lambda suffix:v(src+'_'+suffix)
                act=str(i) if i<2 else '_'+src
                assert x('new')==v('grant'+act)
                assert v('candidate'+act)==x('new')+(v('blocked'+act) if i<2 else 0)
                assert x('new')-x('accepted')==x('pending_delta')==x('rejected')-x('retried')
                assert x('accepted')-x('returned')==x('inflight_delta')
                issued+=x('new');tots[src+'_requests']+=x('new')
                if i<2:
                    rem=x('weight')+x('partial_x')+4*x('fetch_ahead')+x('issued_y')
                    assert x('new')-20*x('tiles')==x('unfinished_credit_delta')
                    if old[i]!=None:
                        assert rem-old[i]==x('unfinished_credit_delta')
                        assert x('inflight')-oldfly[i]==x('inflight_delta') and x('retained')-oldret[i]==x('pending_delta')
                    else:assert rem-x('unfinished_credit_delta')>=0
                    old[i],oldfly[i],oldret[i]=rem,x('inflight'),x('retained')
                    tots[src+'_tiles']+=x('tiles')
                    tots[src+'_unfinished_delta']+=x('unfinished_credit_delta')
                else:
                    for k in ['due','delivered','loss']:tots[src+'_'+k]+=x(k)
            assert issued==v('grants')
            for k in ('slots','grants','natural_idle','gate_idle','blocked0','blocked1'):tots[k]+=v(k)
            if j==400:
                for k,y in tots.items():assert int(r[k])==y,(name,k,y,r[k])
                for i in (0,1):
                    if r['role']!='U':assert int(q[f'npu{i}_max_gap_ps'])==1000000*Fraction(r[f'max_gap{i}_us']);gap+=1
                assert int(q['native_windows'])==400 and all(q[k]=='1' for k in ('checked_cfg','checked_controller','checked_requests','binary_verified'))
                for k in ('isp','display'):
                    assert tots[k+'_due']==(0 if r['role']=='U' else 1080*int(r['hz'])*40//1000)
                    assert tots[k+'_due']==tots[k+'_delivered']+tots[k+'_loss']
    assert set(snap)==set(records) and set(snap.values())=={400}
    print('PASS slots, retained and in-flight, 20-request tile credits, video and reported gaps',d,len(records),count,gap)
def sealed_inputs():
    from pathlib import PurePosixPath
    from datetime import datetime as DT
    assert h(R/'freeze/files.csv')==(R/'freeze/sealed.sha256').read_text().split()[0]
    items=rows('freeze/files.csv')
    external={v['source']:v for v in rows('external/paths.csv')}
    origin=next(PurePosixPath(v['path']).parent for v in items if v['path'].endswith('/PROTOCOL.md'))
    copied=0
    for v in items:
        pp=PurePosixPath(v['path'])
        if pp.name=='gem5.opt':
            assert v['sha256'] in (R/'upstream/version.txt').read_text()
            continue
        dest=R/(pp.relative_to(origin).as_posix() if pp.is_relative_to(origin) else external[str(pp)]['relative'])
        assert dest.resolve().is_relative_to(R) and dest.stat().st_size==int(v['bytes']) and h(dest)==v['sha256'],dest
        copied+=1
    assert copied==len(items)-1==171
    for v in rows('upstream/versions.csv'):
        dest=R/v['relative']
        assert dest.resolve().is_relative_to(R) and h(dest)==v['sha256']
    print('PASS frozen inputs',copied,'plus gem5 hash record only. Machine-side checker re-reads gem5.')
def proof():
    sealed_inputs()
    assert h(R/'freeze/files.csv')==(R/'freeze/sealed.sha256').read_text().split()[0]
    frozen=rows('freeze/commands.csv');assert len(frozen)==212
    manifest=rows('manifest.csv')
    assert [r['case'] for r in frozen]==[r['case'] for r in manifest if r['group'] in ('C','D')]
    selected={u['case']:u for u in rows('launches.csv') if u['selected']=='1'}
    assert Counter(v['group'] for v in selected.values())==Counter(A=24,B=8,C=100,D=112,X=2,probe=6)
    raw={v['path']:v for v in rows('raw_files.csv')}
    for c,v in selected.items():
        p=R/v['path']
        assert v['exit']=='0' and h(p/'command.txt')==v['command_sha256']
        q=json.loads((p/('status.json' if v['group']=='probe' else 'receipt.json')).read_text(encoding='utf-8'))
        assert q['exit']==0 and q['case']==c
        if v['group']=='probe':continue
        assert q['archive']=='verified'
        info=next(x for x in q['raw'] if x['raw_file']=='stats.txt')
        assert int(v['stats_bytes'])==info['raw_bytes'] and info['raw_sha256']==v['stats_sha256']
        assert raw[v['path']+'/'+info['file']]['original_sha256']==info['raw_sha256']
    for r in frozen:
        u=selected[r['case']]
        expected=r['command'].replace('/attempt-01','/'+u['attempt'],1)+'\n'
        assert expected.encode()==(R/u['path']/'command.txt').read_bytes()
    for v in rows('raw_proof.csv'):
        z=selected[v['case']]
        assert v['stats_sha256']==z['stats_sha256'] and v['command_sha256']==z['command_sha256']
    for r in rows('probe_runs/seed_fingerprints.csv'):
        s=int(r['seed_hex'],16)
        data=list(range(65536))
        for j in range(65535,0,-1):
            s^=(s<<13)&((1<<64)-1);s^=s>>7;s^=(s<<17)&((1<<64)-1)
            k=s%(j+1);data[k],data[j]=data[j],data[k]
        seq=struct.pack('<65536I',*data);case=r['seed']+'-'+r['probe_program']
        received=(R/selected[case]['path']/'observed-chain.bin').read_bytes()
        assert (received[24:] if case.endswith('dual') else received)==seq*(2 if case.endswith('dual') else 1)
        assert hashlib.sha256(seq).hexdigest()==r['observed_chain_sha256']
    assert len(rows('probe_runs/seed_fingerprints.csv'))==8
    print('PASS accepted receipts',len(selected),'C/D frozen commands',len(frozen),'observed H/G chains 8')
def compare():
    data=rows('summary.csv')+[r for r in rows('b_compare.csv') if r['role']=='P40']
    by={(v['group'],v['input'],v['role']):v for v in data}
    for c in rows('coverage.csv'):
        rel=[v for v in data if v['group']==c['stage'] and v['role']==c['role']]
        assert len(rel)==int(c['n'])
        for k in ['pass20','pass40','pass80','pass_unlimited','low_slices']:
            assert sum(int(x[k]) for x in rel)==int(c[k])
    for pair in rows('common.csv'):
        group=pair['group']; names=sorted({r['input'] for r in data if r['group']==group})
        scores=Counter()
        for inp in names:
            l,r=[by[(group,inp,pair[k])] for k in ('left','right')]
            x,y=int(l['pass40']),int(r['pass40'])
            scores['new_pass']+=x>y;scores['new_fail']+=x<y
            if x and y:
                scores['common']+=1;scores['left_common']+=int(l['tiles']);scores['right_common']+=int(r['tiles'])
        for k in ('common','new_pass','new_fail','left_common','right_common'):assert scores[k]==int(pair[k])
        if scores['common']:assert abs(float(pair['gain_pct'])-100*(scores['left_common']/scores['right_common']-1))<1e-7
        else:assert pair['gain_pct']=='NA'
    pre=rows('review/output/prefix.csv')
    assert len(pre)==8+4+20*6+16*15 and all(x['matches']=='1' for x in pre)
    assert len(rows('stages/A/regression.csv'))==12 and all(r['errors']=='0' for r in rows('stages/A/regression.csv'))
    checks=rows('crosscheck.csv')
    assert len(checks)==244 and all(x['errors']=='0' and x['windows']=='400' for x in checks)
    trans=rows('time_checks.csv')
    assert len(trans)==(12+8+112)*2 and all(x['errors']=='0' for x in trans)
    print('PASS historical endpoints 12, paired prefixes',len(pre),'dual checks',len(checks),'marker records',len(trans))
def transfer():
    for r in rows('transfer/csv_fingerprints.csv'):
        src=R/'transfer'/r['file']
        with src.open(newline='',encoding='utf-8-sig') as f:d=list(csv.reader(f))
        fp=io.StringIO();csv.writer(fp,lineterminator='\n').writerows(d)
        assert len(d)-1==int(r['rows']) and {len(x) for x in d}=={int(r['cols'])}
        assert hashlib.sha256(fp.getvalue().encode()).hexdigest()==r['sha256']
        join=d[:1]
        for j in range(1,int(r['parts'])+1):
            text=src.with_name(src.stem+f'-part{j:02d}.csv').read_bytes()
            assert len(text)<11000
            z=list(csv.reader(io.StringIO(text.decode('ascii'))));assert z[0]==d[0]
            join+=z[1:]
        assert join==d
    print('PASS complete normalized split tables',len(rows('transfer/csv_fingerprints.csv')))
def main():
    if not __debug__:raise RuntimeError('Use ordinary Python with assertions enabled')
    os.chdir(R)
    check_catalog()
    proof()
    transport()
    compare()
    transfer()
    for args in [['context56.py','check'],['hardware56.py'],['figures/portable_verify.py','.'],['supplemental/bank_signals.py','verify','--full','--timeline','timeline.csv.gz','--calibration','upstream/calibration.csv','--evidence','supplemental/bank_signals.csv.gz','--origins','supplemental/bank_signals_sources.csv']]:
        subprocess.run([sys.executable,'-I','-B',*args],check=True)
    print('PASS SOC56 offline; source files and raw stats remain on the original machine')
if __name__=='__main__':main()
