"""Index the measured mixed workloads. Preserve case IDs and separate all reuses.
Run via python catalog.py in the unzipped copy. No web access is needed.
"""
from auditlib import DATA,ROOT,read,tabulate,write,keyed,check_run,tiles,gap,passed,eq
from pathlib import Path
import csv,json,sys

MODES={'confirm1':'单段确认','confirm2':'双段确认','fixed24':'固定 24','fixed36':'固定 36','replay':'轨迹回放'}
POLICY={'rt':'RT','guard1024':'G','slack4':'S','guard1024_rr':'G + RR'}
PHASE={'original':'原相位','half':'半行','quarter':'四分之一行'}
COLS={'stage':'批次','title':'实验','case':'用例','origin':'运行来源','scope':'分组','fps':'视频 Hz','cycles':'每块周期',
      'ph':'ISP 相位','seed':'地址种子编号','cpu':'流式 CPU','pol':'仲裁','ctl':'发出间隔来源','warm':'预热','grain':'结果就绪',
      'ms':'计量 ms','ipc':'最慢核 IPC 保留率','core':'最慢核号','cpu0_ratio':'核0 保留率','cpu1_ratio':'核1 保留率',
      'cpu2_ratio':'核2 保留率','cpu3_ratio':'核3 保留率','worst_slice_ipc':'最差核段保留率',
      'low_slices':'低于90%的段数','low_core_slices':'低于90%的核段数','isp_loss':'ISP 溢出行','display_loss':'显示欠载行',
      'ok':'联合验收','n0':'NPU0 完成块','n1':'NPU1 完成块','total':'合计块数','rate':'每毫秒完成块',
      'gap0':'NPU0 最长间隔 μs','gap1':'NPU1 最长间隔 μs','gap':'两台中最长 μs','slots':'发出机会','grants':'已授予',
      'idle':'未授予机会','guard_overrides':'联合检查改判','source':'本机 CSV','directory':'台式机 runs 下的索引批次',
      'old_low_slices':'旧浮点口径低段数','old_low_core_slices':'旧浮点口径低核段数'}
HISTORICAL='media-phase-generalization.public'
SUMMARY_NAME='实验批次统计.csv'
GUIDE={
    '1':'01-发出间隔与仲裁顺序.md','1B':'01B-统一预热与反馈放大.md','1C':'01C-两台NPU的服务分配.md',
    '2':'02-CPU程序与反馈.md','3':'03-连续两段确认与固定周期.md','3B':'03B-等机会重排.md',
    '4A':'04A-新相位和不同访问顺序.md','4S':'04S-固定间隔对照.md','4B':'04B-长窗口与累计领先变化.md',
    '4C':'04D-多设备写回粒度.md','4E':'04E-拆开预热与计量.md'}


def batches():
    with (ROOT/'inputs/pc_batches.csv').open(encoding="utf-8-sig",newline='') as f:
        return tabulate(f,'pc_batches.csv')


def item(batch,r):
    stage=batch['stage']
    phase=r['phase']
    case=r['case']
    pol=r['policy']
    m=r.get('mode') or ('replay' if stage in ('1','1B','1C') and r['track']!='live' else 'confirm1')
    if stage=='3B':m='replay'
    track=r.get('track','')
    seed=int(r.get('seed_index') or 0)
    fps=int(r.get('fps') or 75)
    dur=int(r.get('cycles') or 256)
    swaps=r.get("layout")=='swapped'
    denominator=68 if stage=='4B' else 34
    check_run(r,denominator*10)
    scope={'1':'发出时刻与顺序','2':'程序迁移','3':'开发点','4A':'验证','4S':'静态对照','3B':'等机会回放',
           '4B':'加倍时间','1B':'初始状态','1C':'两台轮转','4C':'行时序','4E':'粒度切换'}[stage]
    warm='统一 RT' if r.get('warmup')=='common' else '随策略'
    grain='按行' if r.get('granularity')=='row' else '整块'
    if stage=='4E':
        a,b=r['transition']
        warm,grain=({'B':'整块','R':'按行'}[k] for k in (a,b))
        scope=warm+' → '+grain
    if stage in ('4A','4S'):
        scope='新输入' if seed else ('历史条件回归' if fps>100 else '开发点')
    if stage=='3B':
        control={'self':'C2 原序','shuffle':'同机会重排','strict':'保持相邻变化'}[r['control']]
    elif m=='replay' and track in POLICY:
        control=POLICY[track]+' 轨迹'
    elif m=='replay' and stage=='4C':
        control='整块单段轨迹'
    else:
        control=MODES[m]
    cpu={f"cpu{i}_ratio":float(r[f"cpu{i}_ratio"]) for i in range(4)}
    least=min(range(4),key=lambda i:cpu[f"cpu{i}_ratio"])
    origin='历史复用' if stage=='2' and not swaps else '新仿真'
    directory=batch['directory']
    if origin=='历史复用':
        directory+=f' (原始 {HISTORICAL}/cases/f75-c256-{phase}-{pol})'
    out=dict(stage=stage,title=batch["title"],case=case,origin=origin,scope=scope,fps=fps,cycles=dur,ph=PHASE[phase],seed=seed,
             cpu='0、2' if swaps else '1、3',pol=POLICY[pol],ctl=control,warm=warm,
             grain=grain,ms=denominator,ipc=float(r['min_ipc']),core=least,**cpu,
             worst_slice_ipc=float(r['worst_slice_ipc']),low_slices=int(r['low_slices']),low_core_slices=int(r['low_core_slices']),
             isp_loss=int(r['isp_loss']),display_loss=int(r['display_loss']),ok='通过' if passed(r) else '未通过',
             n0=int(r['npu0_tiles']),n1=int(r['npu1_tiles']),total=tiles(r),rate=round(tiles(r)/denominator,6),
             gap0=float(r['max_gap0_us']),gap1=float(r['max_gap1_us']),gap=gap(r),
             slots=int(r['slots']),grants=int(r['grants']),idle=int(r['slots'])-int(r['grants']),
             guard_overrides=int(r['guard_overrides']),source='data/'+batch['source'],directory=directory)
    out['old_low_slices']=out['low_slices']
    out['old_low_core_slices']=out['low_core_slices']
    assert set(out)==set(COLS)
    return out


def all_items(draft=False,raw=False):
    inventory=batches()
    if not draft:assert {r["stage"] for r in inventory}=={'1','2','3','4A','4B','4S','1B','4C','3B','1C','4E'}
    a=[]
    for b in inventory:
        if draft and not (DATA/b['source']).exists():continue
        group=[item(b,r) for r in read(b['source']) if b['stage']!='4B' or r['window']=='full68']
        assert len(group)==int(b['rows'])
        a+=group
    assert len(a)==len({(r['stage'],r['case']) for r in a})
    if not raw:
        from precision import adjust
        adjust(a)
    return a


def rollup(items,draft):
    rows=[]
    def describe(scope,label,values):
        generated=[r for r in values if r['origin']=='新仿真']
        actual=[r for r in generated if r['ctl'] in ['单段确认','双段确认']]
        fixed=[r for r in generated if r['ctl'] in ['固定 24','固定 36']]
        playback=[r for r in generated if r not in actual and r not in fixed]
        assert all('轨迹' in r['ctl'] or r['stage']=='3B' for r in playback)
        assert len(actual)+len(playback)+len(fixed)==len(generated)
        assert all((r['ok']=='通过')==(r['ipc']>=.90 and not (r['isp_loss'] or r['display_loss'])) for r in generated)
        return dict(批次=scope,项目=label,表中混跑=len(values),历史复用=len(values)-len(generated),新增混跑=len(generated),
                    实时反馈=len(actual),恒定间隔=len(fixed),离线回放=len(playback),
                    新增达标=sum(r['ok']=='通过' for r in generated),新增未达标=sum(r['ok']!='通过' for r in generated),
                    CPU未达标=sum(r['ipc']<.9 for r in generated),ISP溢出用例=sum(r['isp_loss']>0 for r in generated),
                    Display欠载用例=sum(r['display_loss']>0 for r in generated),
                    新增计量毫秒合计=sum(r['ms'] for r in generated),新增采样段合计=sum(r['ms']*10 for r in generated))
    for b in batches():
        group=[r for r in items if r['stage']==b['stage']]
        if draft and not group:continue
        rows.append(describe(b['stage'],b['title'],group))
    summary=describe('合计','全窗混跑',items)
    for key,n in list(summary.items())[2:]:assert n==sum(r[key] for r in rows)
    if not draft:
        assert (summary['表中混跑'],summary['新增混跑'],summary['历史复用'])==(247,243,4)
        assert (summary['实时反馈'],summary['恒定间隔'],summary['离线回放'])==(110,40,93)
        assert summary['新增计量毫秒合计']==243*34+8*34
    with (ROOT/SUMMARY_NAME).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=summary.keys(),lineterminator='\r\n')
        w.writeheader()
        w.writerows([*rows,summary])
    print('Mixed execution ledger:',summary)
    return rows,summary


def traces():
    keys=['wait0','wait1','wait2','wait3','period','slots','isp_new','display_new','tiles0','tiles1','max_core','npu_cumulative','slots_cumulative']
    out={}
    for r in read("s2_timeline.csv"):
        code=r['phase']+'_'+POLICY[r['policy']]
        values=out.setdefault(code,[])
        assert int(r['slice'])==len(values)+1
        values.append([int(r[k]) for k in keys]+[r['flag'],r['action']])
    assert len(out)==4 and all(len(v)==340 for v in out.values())
    return out


def accounting(records,draft):
    by=keyed('control_flow.csv',('stage','case'))
    result=[]
    for r in records:
        key=r['stage'],r['case']
        if draft and key not in by:
            result.append(None)
            continue
        a=by[key]
        q=[int(a[f'{d}_requests']) for d in ('npu0','npu1','isp','display')]
        assert sum(q)==r['grants'] and r['idle']+sum(q)==r['slots']
        assert sum(q[:2])==int(a['pending_delta'])+r['total']*20
        result.append([*q,int(a['pending_delta'])])
    if not draft:assert len(by)==len(result)==247
    return result


def extra_trace(draft):
    if draft and not ((DATA/'dram_steps.csv').exists() and (DATA/'dram_core_100us.csv').exists()):return {}
    mem=keyed('dram_steps.csv',('phase','policy','slice'))
    cpu=keyed('dram_core_100us.csv',('phase','policy','slice'))
    assert mem.keys()==cpu.keys() and len(mem)==1360
    records={}
    for t in read('s2_timeline.csv'):
        key=tuple(t[f] for f in ('phase','policy','slice'))
        m,c=mem[key],cpu[key]
        assert m['case']==c['case'] and t['period']==m['period']==c['period']
        q=[round(float(c[f'ipc_ratio{i}']),8) for i in range(4)]
        q.extend(round(float(m[s]),7) if m[s] else None for s in ('sum_GBps','queue_ns'))
        q.extend([c['slowest_cores'],int(c['low_cores'])])
        assert len(q)==8 and q[7]==sum(v<.9 for v in q[:4])
        code=key[0]+'_'+POLICY[key[1]]
        table=records.setdefault(code,[])
        assert len(table)==int(key[2])-1
        table.append(q)
    assert len(records)==4 and all(len(a)==340 for a in records.values())
    return records


def compare_sets(records,draft):
    """Only compare matched 34-ms conditions across stages 3, 4A and 4S."""
    from collections import defaultdict
    if draft and not (DATA/"s4s_schedule.csv").exists():return []
    fixed={24:[],36:[]}
    for r in read('s4s_schedule.csv'):
        s=int(r["spacing_ns"])
        fixed[s].append(int(r['slots']))
    assert all(len(x)==340 for x in fixed.values())
    a=defaultdict(list)
    by=defaultdict(dict)
    modes=('单段确认','双段确认','固定 24','固定 36')
    for source in ('s3_steps.csv','s4a_steps.csv'):
        for r in read(source):
            if r['case'].startswith('fixed'):continue
            item=a[r['case']]
            assert int(r['slice'])==len(item)+1
            item.append([int(r['period']),int(r['slots']),r['flag'],int(r['cpu']),int(r['request'])])
    for i,r in enumerate(records):
        if r['stage'] not in ('3','4A','4S'):continue
        k=(r['fps'],r['cycles'],r['ph'],r['seed'],r['pol'])
        assert r['ctl'] in modes and r['ctl'] not in by[k]
        assert r['ms']==34 and r['cpu']=='1、3' and r['grain']=='整块' and r['warm']=='随策略'
        by[k][r['ctl']]=i
    assert len(by)==20 and len(a)==40
    series=[]
    for k,ids in by.items():
        hz,cycles,ph,seed,pol=k
        assert set(ids)==set(modes)
        indices=[ids[m] for m in modes]
        r=[records[i] for i in indices]
        assert len(set(t["scope"] for t in r))==1
        g=f"{r[0]['scope']} · {hz} Hz · {ph} · "+(f"种子 {seed} · " if seed else "")+pol
        tracks=[a[t['case']] for t in r[:2]]
        for i,q in enumerate(tracks):
            assert len(q)==340 and sum(d[1] for d in q)==r[i]['slots']
            assert all(d[4]==q[j+1][0] for j,d in enumerate(q[:-1]))
        event=next(i for i,(p,t) in enumerate(zip(*tracks,strict=True)) if p[0]!=t[0])
        assert event>0 and tracks[0][event-1][4]!=tracks[1][event-1][4]
        for i,q in enumerate((24,36)):assert sum(fixed[q])==r[2+i]['slots']
        series.append(dict(title=g,idx=indices,feedback=tracks,first=event))
    return series


def memory_readout(records,draft=False):
    if draft and not (DATA/'dram_low_by_core.csv').exists():return [None]*len(records)
    d=keyed('dram_by_case.csv',('stage','case'))
    masks=keyed('dram_masks.csv',('stage','case'))
    slow=keyed('dram_low_by_core.csv',('stage','case'))
    have_tags=not draft or (DATA/'dram_owner_ledger.csv').is_file()
    if have_tags:
        tags=keyed('dram_owner_ledger.csv',('stage','case','source','direction'))
        inputs=keyed('dram_ingress.csv',('stage','case'))
    assert set(slow)==set(masks) and len(masks)==96
    result=[]
    for r in records:
        k=r['stage'],r['case']
        if k not in masks:
            result.append(None)
            continue
        t=d[k]
        v=slow[k]
        assert int(t['npu_tiles'])==r['total'] and int(t['slots'])==r['slots']
        assert int(v['low_slices'])==r['low_slices']
        low=[int(v[f'cpu{i}_low']) for i in range(4)]
        assert sum(low)==r['low_core_slices']
        more={}
        if have_tags:
            def amount(name,d):
                return int(tags[k+(name,d)]['payload_bytes'])
            reads=[amount(f'cpu{j}.data','rd') for j in range(4)]
            reads.extend([amount(name,'rd') for name in ('npu0','npu1','stream1')])
            writes=[amount(name,'wr') for name in ('writebacks','npu0','npu1','stream0')]
            eq(sum(reads)/34e6,t['read_GBps'])
            eq(sum(writes)/34e6,t['write_GBps'])
            more=dict(readers=reads,writers=writes,retry=int(t['write_retry']),
                      pending=[int(inputs[k][d+'_pending_delta']) for d in ('rd','wr')],
                      waits=[round(float(inputs[k][f'cpu{i}_wait_ns']),5) for i in range(4)])
        result.append(dict(mask=masks[k]['low_mask'].lower(),low=low,streak=int(v['max_streak']),
                           one=int(v['max_one_core_streak']),**more,
                           **{key:round(float(t[key]),9) if t[key] else None for key in
                              ('read_GBps','write_GBps','queue_ns','read_hit','write_hit')}))
    assert sum(q is not None for q in result)==96
    return result


def segment_maps(records,draft=False):
    if draft and not (DATA/'dram_thresholds.csv').is_file():return [None]*len(records)
    from precision import statistics,integer_pair
    from core_attribution import episodes
    from collections import defaultdict
    full=keyed('dram_thresholds.csv',('stage','case'))
    differences=defaultdict(list)
    for r in read('dram_discrepancies.csv'):
        assert int(r['cycles'])==int(r['base_cycles'])
        differences[r['stage'],r['case']].append([int(r['slice']),integer_pair(r),int(r['inst']),int(r['base_inst'])])
    out=[]
    for q in records:
        k=q['stage'],q['case']
        d=full[k]
        bits=d['low_mask'].lower()
        assert len(bits)==q['ms']*10
        values=[int(c,16) for c in bits]
        a,b,num=statistics(values)
        assert a==q['low_slices'] and b==q['low_core_slices']
        streak=episodes([bool(v) for v in values])[1]
        one=max(episodes([bool(v & (1<<i)) for v in values])[1] for i in range(4))
        fixes=sorted(differences[k])
        assert len(fixes)==q['old_low_core_slices']-b
        out.append(dict(bits=bits,num=num,streak=streak,one=one,fixes=fixes,ties=int(d['equal_core_slices'])))
    return out


def job_evidence(records,draft=False):
    if draft and not (DATA/'pc_run_map.csv').exists():return [None]*len(records)
    receipts=keyed('pc_run_map.csv',('stage','case'))
    out=[]
    for r in records:
        key=r['stage'],r['case']
        if r['origin']=='历史复用':
            assert key not in receipts
            out.append(None)
            continue
        q=receipts[key]
        assert r['directory']==q['batch'] and int(q['total_tiles'])==r['total']
        out.append([q[k] for k in ('attempt','started','ended','stats_bytes','stats_sha256','command_sha256','exit')])
    assert len(receipts)==sum(1 for r in out if r)
    return out


def case_checks(records,draft):
    locations={(d['stage'],d['case']):i for i,d in enumerate(records)}
    failed=[None]*len(records)
    changed=[None]*len(records)
    if not draft or (DATA/'control_rejected_cases.csv').exists():
        for r in read('control_rejected_cases.csv'):
            a=locations[r['stage'],r['case']]
            b=locations[r['control_stage'],r['control_case']]
            assert records[a]['ok']=='未通过' and records[b]['ok']=='通过'
            assert int(r['delta_tiles'])==records[a]['total']-records[b]['total']
            failed[a]=[b,int(r['delta_media']),int(r['delta_slots']),int(r['delta_tiles'])]
        assert sum(i is not None for i in failed)==7
    if not draft or (DATA/'switch_decisions.csv').exists():
        by=keyed('switch_measured.csv')
        data=keyed('switch_results.csv',('phase','policy','transition'))
        for (ph,p,t),r in data.items():
            i=locations['4E',r['case']]
            timing=by[r['case']]
            z=[data[ph,p,m]['case'] for m in ('BB','BR','RB','RR')]
            allidx=[locations['4E',case] for case in z]
            turns=next(k for k in read('switch_decisions.csv') if k['phase']==ph and k['policy']==p and k['left']=='BB')
            assert int(turns['delta_total'])==records[allidx[2]]['total']-records[allidx[0]]['total']
            changed[i]=[t,*allidx,int(timing['warm_early']),int(timing['roi_early']),int(turns['first_period_slice'])]
        assert sum(i is not None for i in changed)==16
    return [failed,changed]


def attach_denominators(records,draft=False):
    """Keep the same path and per-core integer fields in both the CSV and filtered downloads."""
    labels=dict(COLS)
    if draft and not (DATA/'pc_case_files.csv').exists():return labels
    paths=keyed('pc_case_files.csv',('stage','case'))
    work=keyed('control_recovered_cores.csv',('stage','case','cpu'))
    links={'run':'混跑原始目录','evidence':'台式机包内混跑目录','baseline_case':'全窗 CPU 基准',
           'baseline_run':'单跑原始目录','baseline_evidence':'台式机包内单跑目录',
           'stats_sha256':'混跑统计 SHA-256','baseline_stats_sha256':'单跑统计 SHA-256'}
    labels.update(links)
    for i in range(4):
        labels['mixInst'+str(i)]=f'核{i} 混跑提交指令'
        labels['baseInst'+str(i)]=f'核{i} 单跑提交指令'
    for r in records:
        k=r['stage'],r['case']
        r.update({f:paths[k][f] for f in links})
        for i in range(4):
            c=work[k+(str(i),)]
            assert c['cycles']==c['base_cycles'] and int(c['cycles'])==r['ms']*10**6
            r['mixInst'+str(i)]=int(c['inst'])
            r['baseInst'+str(i)]=int(c['base_inst'])
            eq(r[f'cpu{i}_ratio'],int(c['inst'])/int(c['base_inst']),1e-14)
        assert set(r)==set(labels)
    return labels


def comparison_table(records,draft=False):
    """Three cohorts by four control modes. Only 80 matched 34 ms windows enter this CSV."""
    if draft and not (DATA/'s4s_all_modes.csv').exists():return
    names={'unseen':'新输入','development':'开发点','regression':'历史条件回归'}
    method={'confirm1':'C1 单段确认','confirm2':'C2 双段确认','fixed36':'固定 36','fixed24':'固定 24'}
    primary={r['case']:r for r in records if r['stage'] in ('3','4A','4S')}
    raw=keyed('s4s_all_modes.csv')
    control=keyed('dram_group_rates.csv',('group','mode','source'))
    assert len(raw)==80 and primary.keys()==raw.keys()
    lines=[]
    for cohort,scope in names.items():
        identities=[]
        for mode,desc in method.items():
            g=[primary[r['case']] for r in raw.values() if r['group']==cohort and r['mode']==mode]
            n=len(g)
            assert n==(12 if cohort=='unseen' else 4)
            assert all(x['ms']==34 and x['scope']==scope and x['ctl']==MODES[mode] for x in g)
            assert all(x['ok']=='通过' and not x['isp_loss'] and not x['display_loss'] for x in g)
            keys={(x['fps'],x['cycles'],x['ph'],x['pol'],x['seed']) for x in g}
            assert len(keys)==n and (not identities or keys==identities[0])
            identities.append(keys)
            ref=control[cohort,mode,'mixed']
            elapsed=n*34
            completed=sum(x['total'] for x in g)
            gapcase=max(g,key=lambda x:x['gap'])
            slow=min(g,key=lambda x:x['ipc'])
            lows=sum(x['low_slices'] for x in g)
            assert n==int(ref['n']) and lows==int(ref['low_slices'])
            eq(completed/elapsed,ref['tile_rate'],1e-12)
            eq(slow['ipc'],ref['min_cpu_ratio'],1e-12)
            assert completed==sum(int(raw[x['case']]['tiles']) for x in g)
            assert max(float(raw[x['case']]['max_gap_us']) for x in g)==gapcase['gap']
            assert all(g[0]['cycles']==x['cycles'] for x in g)
            key=lambda x:x['stage']+' / '+x['case']
            lines.append([scope,desc,n,sum(x['ok']=='通过' for x in g),'、'.join(map(str,sorted({x['fps'] for x in g}))),
                g[0]['cycles'],elapsed,completed,round(completed/elapsed,6),gapcase['gap'],
                round(slow['ipc']*100,6),lows,elapsed*10,round(lows*100/(elapsed*10),6),
                sum(x['isp_loss'] for x in g),sum(x['display_loss'] for x in g),
                round(float(ref['read_GBps']),6),round(float(ref['write_GBps']),6),round(float(ref['queue_ns']),6),
                key(gapcase),key(slow),slow['core'],cohort,mode])
    assert len(lines)==12
    with (ROOT/'四种策略作图表.csv').open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f,lineterminator='\r\n')
        w.writerow(['输入分组','控制方式','条件数','达标数','视频频率集合 Hz','每块周期','合计计量 ms','两台合计块数',
                    '平均吞吐 块每ms','最长单台停顿 μs','最低逐核全窗保留率 %','任一核低于90%段数','100μs总段数',
                    '低段占比 %','ISP溢出行','Display欠载行','DRAM读 GB每秒','DRAM写 GB每秒','读排队均值 ns',
                    '最长停顿对应批次和用例','最低保留率对应批次和用例','最低保留率核号','group','mode'])
        w.writerows(lines)
    print('Chart table: 12 series rows. 80 records reconciled with main CSV, strategy and memory summaries.')


def build(draft=False):
    records=all_items(draft)
    rollup(records,draft)
    comparison_table(records,draft)
    labels=attach_denominators(records,draft)
    path=ROOT/'混合负载总表.csv'
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        wr=csv.writer(f,lineterminator="\r\n")
        wr.writerow(labels.values())
        for r in records:wr.writerow([r[k] for k in labels])
    with path.open("r",encoding="utf-8-sig",newline="") as f:
        assert len(list(csv.reader(f)))==len(records)+1
    html=(ROOT/'viewer.template').read_text(encoding='utf-8')
    def js(v):
        return json.dumps(v,ensure_ascii=False,separators=(',',':'),allow_nan=False).replace('</','<\\/')
    figures=sorted(p.stem for p in (ROOT/'图表').glob('*.svg'))
    assert figures
    reports={k:v for k,v in GUIDE.items() if (ROOT/v).is_file()}
    if not draft:assert set(reports)==set(GUIDE)=={r['stage'] for r in records}
    for k,v in (('DATA',records),('HEADERS',labels),('TRACKS',traces()),('GALLERY',figures),('GROUPS',compare_sets(records,draft)),
                ('FLOW',accounting(records,draft)),('DETAILS',extra_trace(draft)),
                ('MEMORY',memory_readout(records,draft)),('JOBS',job_evidence(records,draft)),('REPORTS',reports),
                ('CHECKS',case_checks(records,draft)),('MASKS',segment_maps(records,draft))):
        token='__'+k+'__'
        assert html.count(token)==1
        html=html.replace(token,js(v))
    (ROOT/"实验结果查询.html").write_text(html,encoding='utf-8',newline='\n')
    print("Indexed",len(records),"rows,",sum(r['origin']=='新仿真' for r in records),"new mixed runs")
    return records

if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without -O')
    build('--draft' in sys.argv)
