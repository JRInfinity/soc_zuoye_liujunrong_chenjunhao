"""Join a sealed desktop index to the independent local results and the CPU baselines."""
from collections import Counter
from pathlib import PurePosixPath
import re
from auditlib import read,keyed,ROOT,write
from catalog import all_items,batches,PHASE,POLICY
from inventory import normalize
from pc_integrity import checked_hash


def historical_files():
    from auditlib import DATA
    # The five-column projection is smaller than historical_runs.csv and separately signed.
    rows,cols,h,_=normalize(DATA/'pc_historical.csv')
    excerpt=(ROOT/'执行记录/归档-只读补查-台式机回执.txt').read_text(encoding='utf-8')
    assert (rows,cols)==(18,5) and ('HISTORY_SHA256 '+h) in excerpt
    historical=keyed('pc_historical.csv',('run',))
    assert len(historical)==len({r['package'] for r in historical.values()})==18
    for run,p in historical.items():
        assert run.startswith('runs/') and '..' not in PurePosixPath(run).parts
        assert int(p['stats_bytes'])>0 and re.fullmatch('r/[0-9]{3}',p['package'])
        for key in ('stats_sha256','command_sha256'):checked_hash(p[key])
    return historical


def reconcile():
    hist=historical_files()
    old={r['package']:name for name,r in hist.items()}
    roles={r['stage']:r['directory'] for r in batches()}
    jobs=keyed('pc_processes.csv',('batch','case','attempt'))
    desktop=keyed('pc_mixed_index.csv',('stage','case'))
    bits=keyed('dram_thresholds.csv',('stage','case'))
    cpus=keyed('control_instruction_evidence.csv',('stage','case','cpu'))
    snapshots=keyed('pc_run_map.csv',('stage','case'))
    items=all_items()
    assert len(items)==len(desktop)==247 and desktop.keys()==bits.keys()
    aliases={'seed_index':'seed','min_ipc':'ipc','npu0_tiles':'n0','npu1_tiles':'n1',
             'max_gap0_us':'gap0','max_gap1_us':'gap1','cycles_second':'cycles'}
    common=['fps','cycles','slots','grants','worst_slice_ipc','guard_overrides','isp_loss','display_loss',
            'old_low_slices','old_low_core_slices','low_slices','low_core_slices']+[f'cpu{i}_ratio' for i in range(4)]
    aliases.update({s:s for s in common})
    modes={'live':'单段确认','confirm1':'单段确认','confirm2':'双段确认','fixed36':'固定 36','fixed24':'固定 24',
           'rt':'RT 轨迹','guard1024':'G 轨迹','replay':'整块单段轨迹','strict':'保持相邻变化',
           'self':'C2 原序','shuffle':'同机会重排'}
    paths={}
    reverse={}
    def resolve(run,package,kind):
        assert re.fullmatch('r/[0-9]{3}',package)
        prefix,batch,folder,case,attempt=PurePosixPath(run).parts
        assert (prefix,folder)==('runs','cases') and '..' not in (batch,case,attempt)
        assert run==paths.setdefault(package,run) and package==reverse.setdefault(run,package)
        if run in hist:
            assert old[package]==run
            return hist[run],'historical'
        assert package not in old
        j=jobs[batch,case,attempt]
        assert j['accepted']=='1' and j['exit_code']=='0' and j['kind']==kind
        return j,'new'
    locations=[]
    targets={}
    bases={}
    for r in items:
        k=(r['stage'],r['case'])
        q=desktop[k]
        md=bits[k]
        assert roles[k[0]]==q['batch']
        assert q['exit_code']=='0' and int(q['quality_pass'])==int(r['ok']=='通过')
        assert int(q['segments'])==r['ms']*10==len(md['low_mask'])
        assert int(q['roi_end_ps'])-int(q['roi_start_ps'])==r['ms']*10**9
        assert q['low_mask']==md['low_mask'] and q['quality_pass']==md['pass_after']
        for p,s in aliases.items():
            assert q[p]==str(r[s]),(k,p,q[p],r[s])
        assert PHASE[q['phase']]==r['ph'] and POLICY[q['policy']]==r['pol'] and modes[q['mode']]==r['ctl']
        assert {'original':'1、3','swapped':'0、2'}[q['layout']]==r['cpu']
        if k[0]=='4E':
            assert len(q['transition'])==2
            assert [{'R':'按行','B':'整块'}[v] for v in q['transition']]==[r['warm'],r['grain']]
        else:
            assert not q['transition'] and {'native':'随策略','common':'统一 RT'}[q['warmup']]==r['warm']
            assert {'row':'按行','block':'整块'}[q['granularity']]==r['grain']
        job,source=resolve(q['run'],q['evidence'],'mixed')
        assert q['origin']==('new' if source=='new' else 'reuse')
        assert (source=='new')==(k in snapshots)==(r['origin']=='新仿真')
        if source=='new':
            expected=snapshots[k]
            assert q['run']==f"runs/{q['batch']}/cases/{k[1]}/{expected['attempt']}"
            for f in ['stats_bytes','stats_sha256','command_sha256','started','ended']:assert job[f]==expected[f]
        else:
            assert k[0]=='2' and q['run'].rsplit('/attempt-',1)[0][5:] in r['directory']
        base,src=resolve(q['baseline_run'],q['baseline_evidence'],'baseline')
        name=q['baseline_case']
        assert all(cpus[k+(str(i),)]['baseline_case']==name for i in range(4))
        label='cpu-only' if name=='stage4b-cpu-only-68ms' else name
        assert PurePosixPath(q['baseline_run']).parent.name==label
        targets[k]=(q['run'],q['evidence'],job,source)
        tup=q['baseline_run'],q['baseline_evidence'],base,src
        assert bases.setdefault(name,tup)==tup
        locations.append(dict(stage=k[0],case=k[1],origin=q['origin'],quality_pass=q['quality_pass'],
                              run=q['run'],evidence=q['evidence'],stats_bytes=job['stats_bytes'],
                              stats_sha256=job['stats_sha256'],command_sha256=job['command_sha256'],
                              baseline_case=name,baseline_origin=src,baseline_run=q['baseline_run'],
                              baseline_evidence=q['baseline_evidence'],baseline_bytes=base['stats_bytes'],
                              baseline_stats_sha256=base['stats_sha256'],baseline_command_sha256=base['command_sha256'],
                              roi_start_ps=q['roi_start_ps'],roi_end_ps=q['roi_end_ps']))
    assert len(bases)==11 and len(paths)==len(reverse)==247+11
    assert len({r['run'] for r in locations})==len({r['evidence'] for r in locations})==247
    assert Counter(t[3] for t in bases.values())=={'historical':3,'new':8}
    # All 106 full controller analyses must trace to original files at the same paths.
    ctrl=keyed('dram_ingress.csv',('stage','case'))
    pairs=[]
    for k,r in ctrl.items():
        run,package,j,src=bases[k[1]] if k[0]=='base' else targets[k]
        assert j['stats_bytes']==r['stats_bytes'] and j['stats_sha256']==r['stats_sha256'],k
        pairs.append(dict(stage=k[0],case=k[1],origin=src,matched_new_job=int(src=='new'),
                          matched_historical=int(src!='new'),batch=PurePosixPath(run).parts[1],
                          attempt=PurePosixPath(run).name,run=run,evidence=package,
                          stats_bytes=r['stats_bytes'],stats_sha256=r['stats_sha256']))
    assert Counter((a['stage']=='base',a['origin']) for a in pairs)=={
        (True,'historical'):3,(True,'new'):7,(False,'historical'):4,(False,'new'):92}
    write('pc_case_files.csv',locations)
    write('pc_stats_matches.csv',pairs)
    print('247 cases and 11 CPU denominators located. 106 DRAM inputs matched by size and SHA-256, including 7 historical.')
    return locations


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without optimization')
    reconcile()
