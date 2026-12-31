"""Dry-run by default. Replay a stored case into a NEW directory only, with its exact argv."""
from pathlib import Path
import os,sys,json,hashlib,datetime,subprocess,argparse,shlex,csv,uuid
R=Path(__file__).resolve().parent
def digest(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(4*1024*1024),b''):h.update(b)
    return h.hexdigest()
def now():return datetime.datetime.now().astimezone().isoformat(timespec='seconds')
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('case');p.add_argument('--execute',action='store_true')
    a=p.parse_args()
    with (R/'attempts.csv').open(newline='') as f:cases=[e for e in csv.DictReader(f) if e['selected']=='1' and a.case in ('ALL',e['case'])]
    assert cases and (not a.execute or len(cases)==1)
    # Reuse only previously verified local computational inputs.
    for ln in (R/'frozen_inputs.sha256').read_text().splitlines():
        h,k=ln.split('  ',1); path=Path(k)
        if not path.exists() or digest(path)!=h: raise RuntimeError('Missing or changed original input: '+k)
    for name in ('run_inputs.csv','replay_dependencies.csv'):
        with (R/name).open() as f:
            for row in csv.DictReader(f):
                assert digest(Path(row['path']))==row['sha256']==digest(R/row['copy'])
    for c in cases:
        src=R/c['path']
        assert digest(src/'command.txt')==c['command_sha256']
        rc=json.loads((src/'receipt.json').read_text())
        argv=shlex.split((src/'command.txt').read_text()); assert argv==rc['argv']
        assert argv[1]=='--outdir='+rc['cwd'] and argv[2]==str(R/'system_direction.py')
        dest=Path('build-work').resolve()/('soc54c-recheck-'+c['case']+'-'+uuid.uuid4().hex[:12])
        argv[1]='--outdir='+str(dest)
        assert not dest.exists() and not any(rc['cwd'] in a for a in argv)
        print('execute' if a.execute else 'verified-dry',c['case'],str(dest))
        if a.execute:
            dest.mkdir(exist_ok=False)
            (dest/'command.txt').write_text(shlex.join(argv)+'\n')
            env=dict(os.environ,LC_ALL='C',TZ='Asia/Shanghai',PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=rc['pythonpath'])
            start=now()
            with (dest/'simulation.log').open('xb') as stream:
                result=subprocess.run(argv,cwd=dest,env=env,stdout=stream,stderr=subprocess.STDOUT)
            state=dict(reference=c['case'],start=start,end=now(),exit=result.returncode)
            (dest/'replay.json').write_text(json.dumps(state,indent=2))
            assert result.returncode==0
            # wall clock and output paths may differ. Check deterministic probes and mappings.
            for key in ('switches.tsv','mapping.json','probe.jsonl','edges.jsonl','openings.jsonl','bank_decisions.jsonl','first_block.jsonl','switch_control.jsonl'):
                raw=next(r for r in rc['raw'] if r['raw_file']==key)
                assert digest(dest/key)==raw['raw_sha256'],key
            print('deterministic raw trace match',c['case'])
if __name__=='__main__':main()
