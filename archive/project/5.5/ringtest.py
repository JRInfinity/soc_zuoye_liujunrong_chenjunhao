"""Separate RV64 functional exporter, distinct from formal timing cases."""
from plan import *
from archive_io import digest,write_json,now
import subprocess,sys
probe=BATCH/'engineering'/'probe_se.py'
program=BATCH/'firmware/pointer-dual-probe'
for i in [0,1,2,3]:
    out=BATCH/'validation'/f'selector{i}'
    done=out/'pass.json'
    if done.exists():continue
    n=len(list(out.glob('attempt-*')))+1
    wd=out/f'attempt-{n:02d}';wd.mkdir(parents=True)
    argv=list(map(str,[BINARY,'--outdir='+str(wd),probe,'--binary',program,'--selector',i]))
    (wd/'command.txt').write_text(shlex.join(argv)+'\n')
    rec=dict(case='probe'+str(i),kind='functional',attempt=wd.name,started=now(),argv=argv,path=str(wd.relative_to(BATCH)))
    write_json(wd/'launch.json',rec)
    with (wd/'simulation.log').open('wb') as o:x=subprocess.run(argv,cwd=wd,stdout=o,stderr=subprocess.STDOUT)
    rec.update(exit=x.returncode,ended=now())
    write_json(wd/'status.json',rec)
    x.check_returncode()
    subprocess.run([sys.executable,'-B','firmware/verify_chain.py',wd/'observed-dual.bin','--selector',str(i),'--out',wd/'audit'],check=True)
    a=json.loads((wd/'audit'/'audit.json').read_text());assert a['execution_receipt_zero']==1
    assert a['expected_chain_sha256']=='51b4017fd60bd48eff2a97bf3b6d01b27d9dc47bbe377a47532729fd2296afd8'
    write_json(done,dict(folder=str(wd.relative_to(BATCH)),selector=i,**{'audit':a}))
(BATCH/'ring.pass').write_text(now()+'\n')
