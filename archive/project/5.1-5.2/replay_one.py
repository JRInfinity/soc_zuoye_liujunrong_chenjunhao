"""Re-execute one measured case, keeping the official evidence read only. Needs the original Linux tree."""
from pathlib import Path
import argparse,os,subprocess,sys,json,shlex,hashlib,csv,tempfile,shutil
from plan import *
from archive_io import digest,archive_file,write_json,now,reserve
from native_support import parse_stats,open_raw
from run import official
def execute(name):
    c=next(c for c in all_cases() if c.name==name)
    reserve()
    orig=official(c)
    status=json.loads((orig/'receipt.json').read_text())
    old=status['argv']
    assert old==arguments(c,Path(status['cwd']))
    assert digest(BINARY)[1] in [p.read_text().split()[0] for p in BATCH.glob('build.*/gem5.sha256')]
    assert Path(old[2]).read_bytes()==(orig/'system_used.py').read_bytes()
    for file in ['run_inputs.csv','replay_dependencies.csv']:
        for item in csv.DictReader((BATCH/file).open()):
            assert digest(Path(item['path']))==digest(BATCH/item['copy'])==(int(item['bytes']),item['sha256'])
    out=ROOT/'runs'/'independent-reproduction'
    out.mkdir(parents=True,exist_ok=True)
    tmp=Path(tempfile.mkdtemp(dir=out,prefix=name+'-'))
    dest=BATCH/'replay-tests'/tmp.name
    dest.mkdir(parents=True,exist_ok=False)
    cmd=arguments(c,tmp)
    assert cmd[0]==old[0] and cmd[2:]==old[2:] and cmd[1]!=old[1]
    print('Scratch',tmp,'new evidence',dest,flush=True)
    (dest/'command.txt').write_text(shlex.join(cmd)+'\n')
    env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',PYTHONPATH=os.pathsep.join([str(BATCH),str(PROJECT)]),TZ='Asia/Shanghai',LC_ALL='C')
    receipt=dict(case=name,source=str(orig),out=str(dest),started=now(),argv=cmd)
    write_json(dest/'launch.json',receipt)
    with (tmp/'simulation.log').open('wb') as f:
        receipt['exit']=subprocess.run(cmd,cwd=tmp,env=env,stdout=f,stderr=subprocess.STDOUT).returncode
    receipt['ended']=now()
    write_json(dest/'status.json',receipt)
    receipt['raw']=[archive_file(p,dest/p.name) for p in sorted(tmp.iterdir()) if p.is_file()]
    write_json(dest/'receipt.json',receipt)
    assert receipt['exit']==0
    checks={}
    names=['probe.jsonl','mapping.json','switches.tsv','edges.jsonl','switch_control.jsonl','run.json']
    if c.kind=='smoke':names+=['ring0.bin','ring1.bin']
    for nm in names:
        with open_raw(orig,nm,'rb') as a,open_raw(dest,nm,'rb') as b:
            checks[nm]=a.read()==b.read()
    checks['native_cumulative_integer_stats']=parse_stats(orig,set())==parse_stats(dest,set())
    write_json(dest/'comparison.json',checks)
    print(checks)
    assert all(checks.values())
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('case',choices=[c.name for c in all_cases()])
    execute(p.parse_args().case)
