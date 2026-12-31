import dispatchF as dd
from analysis_plan import *
from types import SimpleNamespace
from archive_io import digest
from native_support import parse_stats
import subprocess,sys
key='K44-H0-XT275-H1-75-Multi12'
def make():
    a=json.loads(next(r for r in open('planned.jsonl') if json.loads(r)['case']==key))['argv']
    c=key+'-observerCheck'; a[1]=a[1].replace(key,c)
    a[2]=str(BATCH/'system_activity_shadow.py')
    return dict(case=c,argv=a)
if __name__=='__main__':
    dd.stage='diagnostic';guard=dd.lock()
    item=make()
    if sys.argv[1]=='prepare':
        with open('shadow.json','x') as f:print(json.dumps(item),file=f)
        sys.exit()
    assert json.load(open('shadow.json'))==item
    subprocess.run(['sha256sum','--quiet','-c','frozen.sha256'],check=True)
    c=SimpleNamespace(name=item['case'],input=key.rsplit('-',1)[0],mode='multi12',kind='diagnostic')
    assert run.official(key)
    def argv(c,d):
        a=item['argv'][:];a[1]='--outdir='+str(d);return a
    run.arguments=argv
    os.nice(10)
    if not run.official(c):
        dd.event('shadow_start',case=c.name); assert run.launch(c)==0
    m,n=run.official(key),run.official(c)
    rows=[]
    for fn in ['probe.jsonl','edges.jsonl','bank_decisions.jsonl','first_block.jsonl','first_release.jsonl','switches.tsv','cpu2_phase.tsv','mapping.json','switch_control.jsonl','activity_edges.jsonl','cpu0_service.bin']:
        def sha(d):return next(v['raw_sha256'] for v in json.load(open(d/'receipt.json'))['raw'] if v['raw_file']==fn)
        rows.append(dict(file=fn,main=sha(m),shadow=sha(n),differences=int(sha(m)!=sha(n))))
    dd.writer('tables/shadow.csv',rows)
    assert not any(r['differences'] for r in rows)
    assert parse_stats(m,set())==parse_stats(n,set())
    dd.event('shadow_pass',case=c.name,files=len(rows));print('shadow PASS',len(rows),'and 400 native records')
