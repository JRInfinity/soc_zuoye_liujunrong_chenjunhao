#!/usr/bin/env python3
"""Coordinator entry: six NEW gem5 functional launches, never imported implicitly.
Run only after C/D common freeze: python3 -B engineering/run_probes.py --gem5 PATH
Outputs exclusively BATCH/probe_runs; no scientific main-case execution.
"""
from pathlib import Path
import argparse,csv,hashlib,json,shlex,subprocess,sys
from datetime import datetime,timezone
from verify_probe import validate
HERE=Path(__file__).resolve().parent
def now():return datetime.now(timezone.utc).isoformat()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def ledger(base):
    allrows=[]
    for path in sorted(base.glob('*/attempt-*/status.json')):
        r=json.loads(path.read_text());allrows.append({k:r.get(k,'') for k in ('case','attempt','kind','accepted','exit','started','ended','path','binary_sha256','command_sha256','audit_error')})
    if allrows:
        with (base/'attempts.csv').open('w',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,allrows[0],lineterminator='\n');w.writeheader();w.writerows(allrows)
def main():
    p=argparse.ArgumentParser();p.add_argument('--gem5',type=Path,required=True)
    p.add_argument('--seed',nargs='+',choices=['e','g','h'],default=['g','h'])
    a=p.parse_args();base=HERE.parent/'probe_runs';base.mkdir(exist_ok=True)
    rows=[];audits=[]
    for seed in a.seed:
        for kind in ('O','SH','dual'):
            case=seed+'-'+kind;root=base/case;root.mkdir(exist_ok=True)
            accepted=sorted(root.glob('attempt-*/audit.json'))
            if accepted:
                out=accepted[-1].parent;audits.extend(validate(out,seed,kind));continue
            n=1+len(list(root.glob('attempt-*')));out=root/f'attempt-{n:02d}';out.mkdir()
            binary=HERE/'bin'/(case+'-probe')
            argv=list(map(str,[a.gem5.resolve(),'--outdir='+str(out),HERE/'probe_se.py','--binary',binary,'--kind',kind,'--selector',0]))
            cmd=shlex.join(argv)+'\n';(out/'command.txt').write_text(cmd)
            rec=dict(case=case,attempt=out.name,kind='functional',accepted=0,started=now(),path=str(out.relative_to(HERE.parent)),
                binary_sha256=sha(binary),command_sha256=sha(out/'command.txt'),argv=argv)
            (out/'launch.json').write_text(json.dumps(rec,indent=2)+'\n')
            with (out/'simulation.log').open('wb') as f:r=subprocess.run(argv,cwd=out,stdout=f,stderr=subprocess.STDOUT)
            rec.update(exit=r.returncode,ended=now())
            try:
                r.check_returncode();audits.extend(validate(out,seed,kind));rec['accepted']=1
            except Exception as exc:
                rec['audit_error']=repr(exc)
                raise
            finally:
                (out/'status.json').write_text(json.dumps(rec,indent=2)+'\n')
                with (base/'attempts.jsonl').open('a') as f:f.write(json.dumps(rec)+'\n')
                ledger(base)
            rows.append({k:v for k,v in rec.items() if k!='argv'})
    if audits:
        with (base/'seed_fingerprints.csv').open('w',encoding='utf-8',newline='') as f:
            w=csv.DictWriter(f,audits[0],lineterminator='\n');w.writeheader();w.writerows(audits)
    print(json.dumps(dict(launched=len(rows),fingerprint_rows=len(audits),base=str(base)),indent=2))
if __name__=='__main__':main()
