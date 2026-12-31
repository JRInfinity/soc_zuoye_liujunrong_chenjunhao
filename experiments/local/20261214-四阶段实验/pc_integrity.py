"""Reconcile the two computers via canonical CSV hashes and a process ledger.

The simulator and the full stats files stay on the desktop. This comparison
only consumes the original core data exports and the desktop receipts.
"""
from pathlib import PurePosixPath
from collections import defaultdict,Counter
from datetime import datetime
import re
from auditlib import ROOT,DATA,read,keyed,write
from inventory import generators,normalize
from catalog import batches,all_items

# Prefix and stage are explicit since 4B reused several stage 3 case names.
STAGE={'s1':'1','s2':'2','s3':'3','s3b':'3B','s4a':'4A','s4s':'4S','s4b':'4B','s4c':'4C 单机',
       'warm':'1B','rr':'1C','gran':'4C','dram':'2D','switch':'4E'}
MUST_MATCH={'s1_results','s2_results','s3_results','s4a_results','s4s_results','s4b_results',
            'warm_results','rr_results','gran_results','s3b_results','s4c_functional','dram_results','switch_results'}
MUST_MATCH.update({'dram_thresholds','dram_discrepancies','dram_sources','dram_ingress','dram_first_pair',
                   'dram_threshold_audit_PC','dram_threshold_long_PC','control_recovered_cores'})
PROJECTION={'dram_thresholds','dram_discrepancies','dram_sources','dram_ingress','dram_first_pair',
            'dram_threshold_audit_PC','dram_threshold_long_PC','dram_export_receipt','dram_expected_totals',
            'control_recovered_cores'}


def checked_hash(v):
    assert re.fullmatch('[a-fA-F0-9]{64}',v),v
    return v.lower()


def transfer():
    """Compare with the independently produced PC ledger hashes before reading the ledgers."""
    from auditlib import DATA as consumed
    digests=keyed('pc_receipt_hashes.csv',('file',))
    checked=[]
    for local,remote in [('pc_processes.csv','processes.csv'),('pc_fingerprints.csv','signatures.csv'),
                         ('pc_batches_receipt.csv','batch_receipts.csv'),('pc_mixed_index.csv','mixed_index.csv')]:
        rows,cols,h,g=normalize(consumed/local)
        q=digests[remote]
        assert (rows,cols)==(int(q['rows']),int(q['cols']))
        assert h==checked_hash(q['normalized_sha256']) and g==checked_hash(q['sorted_sha256']),(local,h,g)
        checked.append(dict(local=local,desktop=remote,rows=rows,cols=cols,
                            normalized_sha256=h,sorted_sha256=g,complete=1,order_preserved=1))
    write('pc_transfer_check.csv',checked)
    print('Four desktop ledgers matched byte-normalized CSV contents, including row order.')
    return checked


def copies():
    tables=keyed('pc_fingerprints.csv',('batch','relative_path'))
    reverse=defaultdict(list)
    sorted_copy=defaultdict(list)
    for (batch,name),r in tables.items():
        assert int(r['rows'])>=0 and int(r['cols'])>0
        normalized=checked_hash(r['normalized_sha256'])
        ordered=checked_hash(r['sorted_sha256'])
        reverse[normalized].append(r)
        sorted_copy[ordered].append(r)
    generated=generators()
    groups={r['stage']:r['directory'] for r in batches()}
    groups['4C 单机']='phase-reversal-stage4c-p1.public'
    groups['2D']='phase-reversal-memctrl-evidence.public'
    groups['2F']='phase-reversal-stage2f.public'
    matches=[]
    complete=set()
    for p in sorted(DATA.rglob('*.csv'),key=lambda x:x.relative_to(ROOT).as_posix()):
        rel=p.relative_to(ROOT).as_posix()
        if (rel in generated and p.stem not in PROJECTION) or p.stem.startswith('pc_'):continue
        key=p.stem.split('_')[0]
        if p.parent.name=='s2_detail':key='s2'
        if key not in STAGE and p.stem not in PROJECTION:continue
        stage='2F' if p.stem in PROJECTION else STAGE[key]
        n,m,h,b=normalize(p)
        group=groups.get(stage)
        def candidates(key):
            return [v for v in key if int(v['rows'])==n and int(v['cols'])==m]
        exact=candidates(reverse[h])
        ordered=candidates(sorted_copy[b])
        status='exact' if exact else ('permutation' if ordered else 'excerpt_or_unlisted')
        available=exact or ordered
        matches_here=[r for r in available if r['batch']==group]
        if available:
            options=matches_here or available
            prefer=sorted(options,key=lambda r:(not r['relative_path'].endswith('results.csv'),len(r['relative_path']),r['relative_path']))[0]
            assert prefer['sorted_sha256'].lower()==b
            if prefer['batch']==group:complete.add(p.stem)
            else:status+='_different_batch'
        else:prefer={}
        matches.append(dict(stage=stage,input_file=rel,rows=n,cols=m,status=status,
                            local_normalized_sha256=h,local_sorted_sha256=b,
                            desktop_batch=prefer.get('batch',''),desktop_table=prefer.get('relative_path',''),
                            desktop_normalized_sha256=prefer.get('normalized_sha256',''),
                            desktop_sorted_sha256=prefer.get('sorted_sha256','')))
    print('Desktop table comparison:',dict(Counter(r['status'] for r in matches)))
    write('pc_table_matches.csv',matches)
    assert MUST_MATCH<=complete,sorted(MUST_MATCH-complete)
    return matches


def build_evidence():
    """Reconcile the binaries, negative test and directories left empty before launch."""
    binary=keyed('pc_binaries.csv',('original_path',))
    p1,=read('s4c_build.csv')
    p2,=read('switch_build.csv')
    assert len(binary)==4 and p1['new_gem5_sha256']==p2['reference_sha256']
    assert p1['version']==p2['gem5_version']
    assert binary['wsl:'+p1['new_gem5_wsl']]['sha256']==p1['new_gem5_sha256']
    counts=Counter(checked_hash(r['sha256']) for r in binary.values())
    assert counts==Counter([p1['old_gem5_sha256']]*2+[p1['new_gem5_sha256'],p2['gem5_sha256']])
    assert len(counts)==3
    for h in counts:
        sizes={int(b['bytes']) for b in binary.values() if b['sha256']==h}
        assert len(sizes)==1 and min(sizes)>0
    jobs=keyed('pc_processes.csv',('batch','case','attempt'))
    old=keyed('pc_receipt_hashes.csv',('file',))
    assert sum(int(q['commands']) for q in binary.values())==len(jobs)+int(old['historical_runs.csv']['rows'])
    bad,=read('s4c_invalid.csv')
    negative,=[q for q in jobs.values() if q['kind']=='negative']
    assert bad['simulator_instantiated']=='0' and bad['expected_rejection']=='1'
    assert (bad['case'],bad['exit_code'])==(negative['case'],negative['exit_code'])
    assert negative['accepted']=='1' and int(negative['exit_code'])
    missing=keyed('pc_omissions.csv',('path',))
    assert len(missing)==2
    for name,r in missing.items():
        start,batch,probes,cases,case,attempt=PurePosixPath(name).parts
        assert (start,probes,cases,attempt)==('runs','probe_runs','cases','attempt-01')
        assert (batch,case,attempt) not in jobs and r['reason']=='reserved empty directory before launch'
        retry=jobs[batch,case,'attempt-02']
        assert retry['kind']=='probe' and retry['accepted']=='1'
    receipt,=read('pc_archive_receipt.csv')
    assert receipt['original_files']==old['original_files.csv']['rows']
    assert receipt['zip_crc']==receipt['isolated_extract']=='PASS'
    assert 0<int(receipt['zip_bytes'])<int(receipt['payload_bytes'])<int(receipt['original_bytes'])
    assert int(receipt['zip_members'])>len(jobs)
    assert checked_hash(receipt['zip_sha256']) in (ROOT/'执行记录/归档-校验过程-台式机回执.txt').read_text(encoding='utf-8')
    print('Matched four binary paths to three builds, expected rejection and two unlaunched probe slots.')


def processes():
    jobs=keyed('pc_processes.csv',('batch','case','attempt'))
    batches_on_pc=keyed('pc_batches_receipt.csv',('batch',))
    pc={b['stage']:b for b in batches()}
    actual=all_items()
    source={(pc[r['stage']]['directory'],r['case']):r for r in actual if r['origin']=='新仿真'}
    assert len(source)==243
    evidence={}
    totals=[]
    groups=defaultdict(list)
    allstats=0
    timings=[]
    for (batch,case,attempt),r in jobs.items():
        accepted=int(r['accepted'])
        assert accepted in (0,1)
        byte_count=int(r['stats_bytes'] or '0')
        assert byte_count>=0
        allstats+=byte_count
        checked_hash(r['command_sha256'])
        if r['kind']=='negative':
            assert not any(r[f] for f in ('stats_bytes','stats_sha256','started','ended'))
        else:
            assert r['started'] and r['ended'] and byte_count>0
            checked_hash(r['stats_sha256'])
            if accepted:assert r['exit_code']=='0'
            elif r['exit_code']=='0':assert batches_on_pc[batch]['stage']=='4C-p1'
            else:assert batches_on_pc[batch]['stage']=='3' and r['exit_code']=='1'
        if r['started'] and r['ended']:
            begin,end=(datetime.fromisoformat(r[k].replace('Z','+00:00')) for k in ('started','ended'))
            assert end>=begin
            timings.append((begin,end))
        groups[batch].append(r)
        if not accepted or r['kind']!='mixed':continue
        assert (batch,case) in source and (batch,case) not in evidence
        assert r['exit_code']=='0' and byte_count>0
        checked_hash(r['stats_sha256'])
        checked_hash(r['command_sha256'])
        assert r['started'] and r['ended']
        evidence[batch,case]=r
    assert evidence.keys()==source.keys(),('Process mismatch',evidence.keys()^source.keys())
    assert len(timings)==338 and len(jobs)==339
    assert Counter(r['exit_code'] for r in jobs.values())=={'0':330,'1':8,'2':1}
    assert sum(int(q['accepted']) for q in jobs.values())==303
    bound=[]
    for (batch,case),row in source.items():
        q=evidence[batch,case]
        bound.append(dict(stage=row['stage'],case=case,eligible=int(row['ok']=='通过'),roi_ms=row['ms'],
                          total_tiles=row['total'],cpu_min=row['ipc'],isp_loss=row['isp_loss'],display_loss=row['display_loss'],
                          max_gap_us=row['gap'],batch=batch,attempt=q['attempt'],exit=q['exit_code'],
                          started=q['started'],ended=q['ended'],stats_bytes=q['stats_bytes'],
                          stats_sha256=q['stats_sha256'],command_sha256=q['command_sha256']))
    assert set(groups)<=set(batches_on_pc)
    for batch,q in batches_on_pc.items():
        items=groups.get(batch,[])
        accepted=[r for r in items if r['accepted']=='1']
        mixed=[r for r in bound if r['batch']==batch]
        reuse=[r for r in actual if pc[r['stage']]['directory']==batch and r['origin']=='历史复用']
        origin=[r for r in actual if pc[r['stage']]['directory']==batch]
        assert len(reuse)==int(q['historical'])
        assert len(accepted)+int(q['rejected_attempts'])==len(items)
        assert len(items)==int(q['attempts'])
        assert len(accepted)==int(q['accepted'])
        assert len(mixed)+len(reuse)==len(origin)==int(q['mixed'])
        assert sum(r['ok']=='通过' for r in origin)==int(q['quality_pass'])
        assert sum(r['ipc']>=.9 for r in origin)==int(q['cpu_pass'])
        assert sum(r['isp_loss']==r['display_loss']==0 for r in origin)==int(q['media_pass'])
        for name,field in [('baseline','baselines'),('functional','functional'),('warmup_short','warmup_short'),
                           ('probe','probes'),('negative','expected_negative')]:
            assert sum(r['kind']==name for r in accepted)==int(q[field]),(batch,field)
        totals.append(dict(stage=q['stage'],batch=batch,processes=len(items),accepted=len(accepted),new_mixed=len(mixed),
                           reused_mixed=len(reuse),expected_negative=int(q['expected_negative']),
                           mixed_pass=sum(r['eligible'] for r in mixed),mixed_fail=sum(1-r['eligible'] for r in mixed),
                           nonzero_exit=sum(r['exit_code'] not in ('','0') for r in items),
                           unexpected_exit=sum(r['exit_code']!='0' and r['kind']!='negative' for r in items),
                           unselected_normal=sum(r['exit_code']=='0' and r['accepted']=='0' for r in items),
                           no_stats=sum(not int(r['stats_bytes'] or '0') for r in items),
                           total_stats_bytes=sum(int(r['stats_bytes'] or '0') for r in items),
                           stats_digests=sum(bool(r['stats_sha256']) for r in items)))
    write('pc_run_map.csv',bound)
    write('pc_process_totals.csv',totals)
    assert sum(r['total_stats_bytes'] for r in totals)==allstats
    assert sum(r['new_mixed'] for r in totals)==len(bound)
    assert sum(r['unexpected_exit'] for r in totals)==8 and sum(r['unselected_normal'] for r in totals)==28
    assert sum(r['reused_mixed'] for r in totals)==4 and sum(r['mixed_pass'] for r in totals)==236
    assert sum(r['mixed_fail'] for r in totals)==7
    print('Process ledger:',len(jobs),'processes. Mixed outputs matched:',len(bound),'stats bytes total:',allstats)
    return jobs,totals


def audit():
    transfer()
    build_evidence()
    result=copies()
    jobs,totals=processes()
    from pc_locations import reconcile
    reconcile()
    return result,jobs,totals


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without optimization')
    audit()
