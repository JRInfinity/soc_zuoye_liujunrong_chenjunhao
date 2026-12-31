"""Freeze provenance and a small, self-consistent offline receipt bundle."""
from plan import *
from run import official
from archive_io import digest,now
from native_support import table,csv_rows
import csv,json,io,hashlib,gzip,sys
from audit import output
def sha(p):return digest(p)[1]
def load(p):return json.loads(p.read_text())
def freeze():
    rows=[]; raw=[]; methods=[]; hardware=[]; checks=[]; inputs={}
    from configparser import ConfigParser
    experiments=all_cases()
    for c in experiments:
        for run in sorted((BATCH/'runs'/c.name).glob('attempt-*')):
            command=run/'command.txt'
            meta=load(run/'receipt.json') if (run/'receipt.json').exists() else load(run/'launch.json')
            selected=run==official(c)
            if selected:
                assert meta['archive']=='verified' and meta['exit']==0
                assert (output(c)/'audit.json').is_file()
                if c.kind!='smoke':
                    assert (output(c)/'independent.json').is_file()
                    assert (BATCH/'data/exports'/(c.name+'-'+run.name)/'audit.json').is_file()
            lookup={v['file']:v for v in meta.get('raw',[])}
            stats=next((v for v in lookup.values() if v['raw_file']=='stats.txt'),{})
            rows.append(dict(case=c.name,kind=c.kind,attempt=run.name,selected=int(selected),
              exit=meta.get('exit',''),started=meta['started'],ended=meta.get('ended',''),
              path=run.relative_to(BATCH).as_posix(),stats_bytes=stats.get('raw_bytes',''),
              stats_sha256=stats.get('raw_sha256',''),command_sha256=sha(command),config_sha256=sha(run/'config.ini') if (run/'config.ini').is_file() else ''))
            for f in sorted(run.iterdir()):
                if not f.is_file():continue
                v=lookup.get(f.name)
                n,h=digest(f)
                if v is not None:
                    assert n==v['archive_bytes']
                    if v['codec']=='identity':assert h==v['raw_sha256']
                raw.append(dict(case=c.name,attempt=run.name,path=f.relative_to(BATCH).as_posix(),bytes=n,sha256=h,
                     raw_file=v['raw_file'] if v else f.name,raw_bytes=v['raw_bytes'] if v else n,raw_sha256=v['raw_sha256'] if v else h,
                     codec=v['codec'] if v else 'identity'))
            if not selected:continue
            args=meta['argv']
            for arg in ('--binary','--binary-second','--cpu0-binary','--input','--input-second'):
                if arg in args:
                    f=Path(args[args.index(arg)+1])
                    if str(f) not in inputs:
                        n,h=digest(f)
                        alt=BATCH/('model/input' if arg.startswith('--input') else 'inputs')/f.name
                        assert digest(alt)==(n,h)
                        inputs[str(f)]=dict(argument=arg,path=str(f),copy=alt.relative_to(BATCH).as_posix(),bytes=n,sha256=h)
            r=load(run/'run.json')
            cfg=ConfigParser(interpolation=None,strict=False);cfg.read(run/'config.ini')
            a=load(output(c)/'audit.json')
            hardware.append(dict(case=c.name,run=a['path'],mode=r['mode'],clock_ps=r['clock_period_ticks'],
                cpu0=cfg['system.cpu0']['type'],cpu_count=r['cpu_count'],channels=r['memory_channels'],
                xbar=cfg['system.membus']['type'],L1D=cfg['system.cpu0.dcache']['size'],L2=cfg['system.l2cache']['size'],
                dram_mapping=cfg['system.mem_ctrl.dram']['addr_mapping'],fps=cfg['system.stream0']['fps'],
                policy=r['dma_policy'],p=r['budget_period'],command=r['online_mode'],phase=r['dynamic_phase_us'],
                first3=r['blind_first_cpu3_us'],npu0_cycles=cfg['system.npu0']['compute_cycles'],
                npu1_cycles=cfg['system.npu1']['compute_cycles'],layout=r['mapping_layout'],
                roi_start_ps=r['roi_start'],roi_end_ps=r['roi_end'],markers=a['switch_count'],max_error_ps=a['max_error_ps']))
            if c.kind=='smoke':continue
            seg=csv_rows(output(c)/'segments_100us.csv')
            v={k:sum(int(x[k]) for x in seg) for k in seg[0] if k.startswith('device')}
            ctl=dict(case=c.name,segments=len(seg),slots=a['slots'],grants=a['grants'],natural=a['natural_idle'],blocked=a['gate_idle'],
              events_checked=a['edges'],max_slot_error=a['max_opportunity_error'],same_tick=a['same_tick'])
            for i,dev in enumerate(('npu0','npu1','isp','display')):
                ctl[dev+'_requests']=a[dev+'_requests']
                for key in ('accept','response','inflight_delta','retained_delta','rejected','retry'):
                    ctl[dev+'_'+key]=v[f'device{i}_'+key]
            for j in range(2):
                ctl['npu%d_unfinished_credit_delta'%j]=a['npu%d_unfinished_delta'%j]
                ctl['npu%d_tiles'%j]=a['npu%d_tiles'%j]
            ctl.update(isp_deadlines=a['isp_due'],display_deadlines=a['display_due'],transport_pass=1,dram_pass=1,block_credit_pass=1)
            checks.append(ctl)
    assert sum(row['selected'] for row in rows)==len(experiments)
    table(BATCH/'attempts.csv',rows);table(BATCH/'raw_files.csv',raw)
    table(BATCH/'hardware.csv',hardware);table(BATCH/'conservation.csv',checks)
    table(BATCH/'run_inputs.csv',inputs.values())
    deps=[]
    for src in [BATCH/v for v in ('system_direction.py','direction_driver.py','probe_reference.py','address_layout.py','schedule.py','plan.py')]+[ROOT/'gem5/configs/learning_gem5/part1/caches.py']:
        f=src
        if src.name=='caches.py':
            f=BATCH/'model'/'caches.py'
            if not f.exists():f.write_bytes(src.read_bytes())
        assert digest(src)==digest(f)
        n,h=digest(src)
        deps.append(dict(path=str(src),copy=f.relative_to(BATCH).as_posix(),bytes=n,sha256=h))
    table(BATCH/'replay_dependencies.csv',deps)
    print(now(),'attempts',len(rows),'raw files',len(raw),'archived bytes',sum(r['bytes'] for r in raw),'decoded bytes',sum(r['raw_bytes'] for r in raw))
if __name__=='__main__':freeze()
