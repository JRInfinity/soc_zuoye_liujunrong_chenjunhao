"""Validate the order, paired identities and primary/second raw evidence. No gem5."""
from offlineD import *
import shlex
def loadj(p):return json.loads(Path(p).read_text(encoding='utf8'))
def single(p):
    a=list(read(p));assert len(a)==1,p
    return a[0]
def proof(complete=True):
    for fn in ['regress.sha256','frozen.sha256','firmware.sha256','baseline/proof.sha256']:
        print(fn,hashed(fn),'files OK',flush=True)
    hist=loadj('checkD/history-attempt01/summary.json')
    assert hist['roles']==204 and hist['error_records']==0
    refs=keyed('references.csv')
    assert len(refs)==len(keyed('baseline/reference_summary.csv'))==204
    for name,v in refs.items():
        d=Path('baseline/proof')/name
        assert sha(d/'command.txt')==v['command'] and sha(d/'receipt.json')==v['receipt'],name
        r=loadj(d/'receipt.json')
        assert r['case']==name and r['exit']==0
        assert next(t for t in r['raw'] if t['raw_file']=='stats.txt')['raw_sha256']==v['stats']
    prev=b'';s=set();launches={};done=set();f=set()
    for i,b in enumerate(Path('order.jsonl').read_bytes().splitlines(True),1):
        v=json.loads(b)
        assert v['seq']==i and v['prev']==hashlib.sha256(prev).hexdigest(),i
        prev=b
        stage=v['stage'];tag=v['event']
        if tag=='seal':
            assert v['sha']==sha('regress.sha256' if stage=='regression' else 'frozen.sha256')
            assert stage=='regression' or 'regression' in f
            s.add(stage)
        if tag=='checked':assert sha(v['file'])==v['sha']
        if tag=='dispatch':
            assert stage in s and v['n']==len(v['cases'])
            for case in v['cases']:
                assert case not in launches
                launches[case]=stage
        if tag=='done':
            assert v['ok'] and v['case'] in launches and v['case'] not in done
            done.add(v['case'])
        if tag=='complete':
            assert not v['failed'] and v['remaining']==0
            f.add(stage)
    test=keyed('regress.csv');dev=keyed('cases.csv')
    assert len(test)==8 and len(dev)==76 and set(launches)==set(test)|set(dev)
    assert Counter(x['role'] for x in dev.values())==dict(Zero12=34,Zero20=32,P16=5,P20=5)
    assert Counter(x['group'] for x in dev.values() if x['role']=='Zero20')==Counter(x['group'] for x in refs_as_cases() if x['role']=='U' and x['group']!='heavy')
    assert all(v['base_case']==v['input']+'-U' and v['base_case'] in refs for v in dev.values())
    print('PASS history, frozen plans and chained events',len(refs),i,len(launches),len(done),flush=True)
    if not complete:return
    assert f=={'regression','development'} and set(launches)==done
    orig=keyed('inventory/attempts.csv')
    assert orig.keys()==done
    cm={x['case']:x['argv'] for path in ('regress.jsonl','planned.jsonl') for x in map(json.loads,Path(path).read_text(encoding='utf8').splitlines())}
    assert cm.keys()==done
    settings=keyed('checkD/new-final-01/new_runs.csv')
    assert settings.keys()==done and all(x['match']=='1' for x in settings.values())
    cross=single('reviewD/formal-crosscheck-01/status.csv')
    assert int(cross['mismatches'])==0 and int(cross['compared'])==76 and int(cross['windows'])==30400
    for k,p in [('summary','summary.csv'),('windows','windows.csv.gz')]:
        assert sha('tables/'+p)==cross[k+'_sha256']
    reg=keyed('tables/regression.csv')
    assert reg.keys()==test.keys() and all(x['diff']=='0' and x['windows']=='400' for x in reg.values())
    active=set()
    for p in [Path('reviewD/regression-review-01/status.csv'),*sorted(Path('reviewD').glob('wave-*/status.csv'))]:
        a=single(p)
        if a['errors']!='0':continue
        assert a['requested']==a['audited'] and int(a['windows'])==int(a['audited'])*400
        for t in read(p.parent/'raw_receipts.csv'):
            name=t['case']; r=orig[name]
            active.add(name)
            assert t['stats_sha256']==r['stats_sha256'] and t['command_sha256']==r['command_sha256']
            assert int(t['probe_points'])==401 and int(t['native_windows'])==400
            if name in dev:
                assert int(t['fine_points'])==10001 and t['baseline_stats_sha256']==refs[dev[name]['base_case']]['stats']
    assert active==done
    for name,r in orig.items():
        d=Path(r['path']);v=loadj(d/'receipt.json')
        assert r['exit']=='0' and int(r['pid'])==v['gem5_pid'] and v['exit']==0
        assert v['argv']==cm[name]==shlex.split((d/'command.txt').read_text(encoding='utf8')),name
        assert r['command_sha256']==sha(d/'command.txt')==settings[name]['command_sha256']
        assert int(r['registered'])==len(v['raw']) and v['archive']=='verified'
        st=next(x for x in v['raw'] if x['raw_file']=='stats.txt')
        assert str(st['raw_bytes'])==r['stats_bytes'] and st['raw_sha256']==r['stats_sha256']
        for x in v['raw']:
            if x['raw_file'] in ('config.ini','run.json','mapping.json','probe_schema.json','switches.tsv','cpu0_phase.tsv'):
                assert sha(d/x['file'])==x['raw_sha256'],(name,x['file'])
    print('PASS independent crosscheck, actual launches, command, configuration and original hashes',len(active),flush=True)
def refs_as_cases():
    return list(read('baseline/reference_summary.csv'))
if __name__=='__main__':
    os.chdir(ROOT);proof('--partial' not in sys.argv)
