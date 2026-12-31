"""Read-only stand-alone SOC57E archive verification. Python 3.10+, no gem5 required."""
from pathlib import Path
import sys,os
sys.path.insert(0,str(Path(__file__).resolve().parent))
from offlineE import *
from sealcheckE import proof,single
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
    assert {'summary.csv','case.csv','widths.csv','phase.csv','paired.csv','groups.csv','hard.csv','audit.csv'}<=names
    print('PASS compact CSVs and split reassembly',len(names),flush=True)
def compare(S):
    ids=[t['input'] for t in S.values() if t['role']=='U']
    assert len(ids)==32 and len(set(ids))==32
    hard={'V2-H1-75','V2-H1-90','I48-H0-XV2-75','V2-H0-XI48-75','V2-H0-XI48-90'}
    scopes=defaultdict(list)
    for key in ids:
        g=S[key+'-U']['group'];scopes[g].append(key)
        if g!='heavy':scopes['all'].append(key)
        if key in hard:scopes['hard'].append(key)
    assert len(scopes['all'])==32 and len(scopes['phase'])==8
    assert len(list(read('tables/primary.csv')))==288
    for r in read('tables/coverage.csv'):
        chosen=[S[key+'-'+r['role']] for key in scopes[r['group']]]
        assert len(chosen)==int(r['n'])
        for k in ('cpu_pass','media_pass','pass20','pass40','pass80','pass_unlimited'):
            assert sumint(chosen,k)==int(r[k]),(r,k)
        assert int(r['worst_low'])==max(int(x['low_slices']) for x in chosen)
    for r in read('tables/aggregate.csv'):
        paired=[(S[key+'-'+r['ref']],S[key+'-'+r['candidate']]) for key in scopes[r['group']]]
        both=[(a,b) for a,b in paired if a['pass40']==b['pass40']=='1']
        assert len(both)==int(r['both']) and len(paired)==int(r['n'])
        for k,z in [('lost','10'),('rescued','01'),('neither','00')]:
            assert sum(a['pass40']+b['pass40']==z for a,b in paired)==int(r[k])
        if both:
            for i,o in enumerate('ab'):
                for f in ('tiles','npu0_tiles','npu1_tiles','npu0_requests','npu1_requests'):
                    assert sum(int(a[i][f]) for a in both)==int(r[f+'_'+o])
            assert abs(100*(int(r['tiles_b'])/int(r['tiles_a'])-1)-float(r['pct']))<1e-9
        else:assert r['pct']=='NA'
    for r in read('tables/paired.csv'):
        a,b=[S[r['input']+'-'+r[k]] for k in ['ref','candidate']]
        assert a['base_case']==b['base_case']==r['input']+'-U'
        assert int(r['d_low'])==int(b['low_slices'])-int(a['low_slices'])
        if a['pass40']==b['pass40']=='1':assert int(r['common_dtiles'])==int(b['tiles'])-int(a['tiles'])
        else:assert r['common_pct']==r['common_dtiles']=='NA'
    for name,values in groupby(read('tables/phase.csv'),lambda z:z['case']):
        vs=list(values)
        assert len(vs)==3 and sumint(vs,'n')==400 and sumint(vs,'low')==int(S[name]['low_slices'])
        assert sumint(vs,'tiles0')+sumint(vs,'tiles1')==int(S[name]['tiles'])
    for t in read('transfer/summary.csv'):
        s=S[t['case']]
        assert int(t['low'])==int(s['low_slices']) and int(t['tiles'])==int(s['tiles'])
        assert t['pass40']==s['pass40']
    for t in read('tables/identical.csv'):
        p,q=[S[t[k]] for k in ('first','other')]
        for z in ('input','gate_idle','npu0_tiles','npu1_tiles','work_stores','work_loads','low_slices','pass40'):assert p[z]==q[z]
    print('PASS coverage, stages, common-input comparisons, same schedules',flush=True)
def inventory(full):
    n=t=0
    for x in read('inventory/raw_files.csv'):
        p=Path(x['path'])
        if full or p.is_file():
            assert p.stat().st_size==int(x['stored']) and sha(p)==x['sha256'],p
            n+=1
            if full and p.suffix=='.gz':
                h=hashlib.sha256();sz=0
                with gzip.open(p,'rb') as f:
                    for b in iter(lambda:f.read(2**20),b''):h.update(b);sz+=len(b)
                assert sz==int(x['raw_bytes']) and h.hexdigest()==x['raw_sha256']
        t+=1
    print('PASS stored run files checked',n,'of',t,'full original mode',full,flush=True)
def run():
    os.chdir(ROOT)
    if Path('content.csv').exists():
        index=list(read('content.csv'))
        for x in index:
            p=Path(x['path'])
            assert not p.is_absolute() and '..' not in p.parts and p.is_file()
            assert int(x['bytes'])==p.stat().st_size and sha(p)==x['sha256'],p
        assert len(index)==len(set(x['path'] for x in index))
        print('PASS payload SHA-256',len(index),flush=True)
    for path in ['REPORT.md','README.md','PROCESS.md']:
        for target in re.findall(r'\]\(([^)]+)\)',Path(path).read_text(encoding='utf8')):
            if not target.startswith('#'):assert (ROOT/target.split('#')[0]).is_file(),target
    proof()
    inventory('--raw' in sys.argv)
    transfer()
    S=keyed('tables/summary.csv')
    M=keyed('tables/low_masks.csv')
    assert len(S)==288 and S.keys()==M.keys()
    scores(S,M,['baseline/C.csv.gz','baseline/D.csv.gz','tables/windows.csv.gz'])
    compare(S)
    from verify_mechanism import validate_actions
    validate_actions(S)
    print('SOC57E PASS')
if __name__=='__main__':run()
