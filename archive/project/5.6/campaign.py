from plan import *
from run import launch,official
from archive_io import now,write_json,reserve
from concurrent.futures import ThreadPoolExecutor,as_completed
import fcntl,sys,traceback,subprocess
def log(**kw):
    row=dict(time=now(),pid=os.getpid(),**kw)
    print(json.dumps(row),flush=True)
    with open('progress.jsonl','a') as f:f.write(json.dumps(row)+'\n')
def execute(wave,n):
    lock=open(ROOT/'batch.lock','a+')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    assert 1<=n<=18
    reserve()
    assert subprocess.call(['sha256sum','-c','protocol.sha256'])==0
    work=mains()
    if wave=='ends':cs=work[:12]
    elif wave=='interior':cs=work[12:24]
    elif wave=='B':cs=work[24:32]
    elif wave=='timing':cs=probes()
    elif wave in ('C','D','CD'):
        assert Path('freeze/sealed.sha256').is_file() and Path('freeze/probe.pass').is_file()
        subprocess.run(['python3','-B','seal.py','check'],check=True)
        cs=[x for x in work if x.group in wave]
    else:raise ValueError(wave)
    write_json(BATCH/'pid.json',dict(pid=os.getpid(),wave=wave,time=now(),jobs=n))
    todo=[c for c in cs if not official(c)]
    for c in todo:
        argv=arguments(c,ROOT/'runs'/c.name/'attempt-01')
        for arg in ['--input','--input-second','--binary','--cpu0-binary','--binary-second']:
            assert Path(argv[argv.index(arg)+1]).is_file(),arg
    log(wave=wave,expected=len(cs),todo=len(todo),jobs=n)
    errors=0
    with ThreadPoolExecutor(n) as ex:
        pool={ex.submit(launch,c):c for c in todo}
        for f in as_completed(pool):
            c=pool[f]
            try:
                rc=f.result()
                assert not rc and official(c),rc
                log(wave=wave,case=c.name,outcome='ok',path=str(official(c).relative_to(BATCH)))
            except Exception as e:
                traceback.print_exc();errors+=1;log(wave=wave,case=c.name,outcome='failed',reason=repr(e))
    log(wave=wave,errors=errors,finished=True)
    return int(errors>0)
if __name__=='__main__':sys.exit(execute(sys.argv[1],int(sys.argv[2])))
