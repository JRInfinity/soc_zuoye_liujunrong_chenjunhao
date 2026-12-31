from pathlib import Path
import difflib
for fn,a,b in [('system_direction.py','        def record_phase(code, tick):',r'''        def record_phase(code, tick):
            if 8000 <= code < 8080:
                j=code-8000
                when=args.dynamic_epoch_ns*1000+j*500000000
                assert tick>=when
                with (out/'cpu0_phase.tsv').open('a') as z:
                    if j==0:z.write('index\ttarget_tick\tactual_tick\tstate\n')
                    z.write(f"{j}\t{when}\t{tick}\t{['compute','stream'][j%2]}\n")
                return'''),('run.py','result=subprocess.run(argv,cwd=local,env=env,stdout=output,stderr=subprocess.STDOUT)',"""proc=subprocess.Popen(argv,cwd=local,env=env,stdout=output,stderr=subprocess.STDOUT)
        meta['gem5_pid']=proc.pid
        write_json(public/"pid.json",dict(case=case.name,pid=proc.pid,started=meta['started']))
        print(now(),case.name,"gem5_pid",proc.pid,flush=True)
        rc=proc.wait()""")]:
    p=Path(fn);s=p.read_text();t=s.replace(a,b).replace('result.returncode','rc')
    assert s!=t
    p.write_text(t)
    Path(fn+'.diff').write_text(''.join(difflib.unified_diff(s.splitlines(True),t.splitlines(True),'5.6/'+fn,'5.7A/'+fn)))
