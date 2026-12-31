"""One actual gem5 rerun in a new, independent outdir; --check never simulates."""
import argparse,os,sys,subprocess,shlex,json,datetime,hashlib,tempfile
from pathlib import Path
from offlineF import sha,hashed,ROOT
def main():
    os.chdir(ROOT)
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('case');p.add_argument('--gem5-root',type=Path)
    p.add_argument('--check',action='store_true')
    p.add_argument('--output',type=Path)
    a=p.parse_args()
    hashed('frozen.sha256')
    rows=[json.loads(s) for f in ('planned.jsonl','regress.jsonl') for s in open(f)]
    rows.append(json.load(open('shadow.json')))
    cmd=next(z['argv'][:] for z in rows if z['case']==a.case)
    files={Path(x.strip().split(None,1)[1]).name:x.split()[0] for x in open('external.sha256')}
    g=a.gem5_root.resolve() if a.gem5_root else Path(cmd[cmd.index('--gem5-source')+1])
    cmd[0]=str(g/'build/RISCV/gem5.opt')
    cmd[2]=str(ROOT/Path(cmd[2]).name)
    cmd[cmd.index('--gem5-source')+1]=str(g)
    for k in ['--binary','--binary-second','--cpu0-binary','--input','--input-second']:
        i=cmd.index(k)+1;old=Path(cmd[i])
        dest=ROOT/old.parent.name/old.name if old.parent.name in ('firmwareC','firmwareF') else ROOT/'supportF'/old.name
        assert dest.is_file()
        cmd[i]=str(dest)
    for f in [g/'configs/learning_gem5/part1/caches.py',Path(cmd[0])]+[ROOT/'supportF'/n for n in files if n!='gem5.opt']:
        assert sha(f)==files[f.name],f
    if a.check:print('PASS dry check',a.case);return
    if not a.output:p.error('Specify a new outdir via --output')
    out=a.output.resolve()
    assert not out.exists() and ROOT not in out.parents
    out.mkdir(parents=True,exist_ok=False);cmd[1]='--outdir='+str(out)
    env=dict(os.environ,PYTHONPATH=os.pathsep.join((str(ROOT),str(ROOT/'supportF'))),PYTHONDONTWRITEBYTECODE='1',LC_ALL='C',TZ='Asia/Shanghai')
    (out/'command.txt').write_text(shlex.join(cmd)+'\n')
    now=lambda:datetime.datetime.now().astimezone().isoformat()
    record=dict(case=a.case,started=now(),argv=cmd)
    with (out/'simulation.log').open('xb') as log:
        proc=subprocess.Popen(cmd,cwd=out,env=env,stdout=log,stderr=subprocess.STDOUT)
        record.update(pid=proc.pid,exit=proc.wait(),ended=now())
    sources=sorted(ROOT.glob('runs/'+a.case+'/attempt-*/receipt.json'))
    receipt=json.load(open(sources[-1]))
    fixed={'probe.jsonl','bank_decisions.jsonl','mapping.json','edges.jsonl','cpu2_phase.tsv','switches.tsv','width_witness.jsonl','cpu0_service.bin'}
    record['mismatches']=[d['raw_file'] for d in receipt['raw'] if d['raw_file'] in fixed and (not (out/d['raw_file']).is_file() or sha(out/d['raw_file'])!=d['raw_sha256'])]
    (out/'rerun_receipt.json').write_text(json.dumps(record,indent=2)+'\n')
    assert record['exit']==0 and not record['mismatches'],record['mismatches']
    print('Matched original',a.case)
if __name__=='__main__':main()
