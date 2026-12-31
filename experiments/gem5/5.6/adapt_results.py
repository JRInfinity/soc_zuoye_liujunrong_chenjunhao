from pathlib import Path
x=Path('../5.5/results.py').read_text().split('def contrast(')[0]
def edit(a,b):
 global x
 assert a in x,a
 x=x.replace(a,b)
edit("def scope(c):return {'C':'A','M':'B','H':'C-high','T':'C-offset'}[c.addr[0]]","def scope(c):return 'B' if c.group=='R' else c.group")
edit("    case=c.name;u=","    global EPOCH\n    EPOCH=c.epoch_ms*1000*US\n    case=c.name;u=")
edit("base=Case(c.addr,'cpu-only')","base=next(x for x in all_cases() if x.input==c.input and x.role=='U')")
edit('c.addr','c.layout')
edit('if c.layout not in cache:cache[c.layout]=read(base)','if c.input not in cache:cache[c.input]=read(base)')
edit('comp=cache[c.layout]','comp=cache[c.input]')
edit("    q=SCENES[c.layout]\n    states=[q[0],q[1],q[0]]","""    q=SCENES.get(c.layout)
    states=[q[0],q[1],q[0]] if q else [c.layout]
    assert len(mm)==len(states)-1
    out.update(version=c.version,epoch_ms=c.epoch_ms,seed=c.seed,first1_us=c.first1_us,first3_us=c.first3_us,
               cpu0_ipc=out['cpu0_inst']/out['cpu0_cycles'],cpu0_u_ipc=out['base_cpu0_inst']/out['base_cpu0_cycles'],
               targets_per_ki=1000*info['cpu0_targets']/out['cpu0_inst'],source='old55' if c.group=='R' else 'new')""")
edit("want=int(act!='B')","want=int(act!='B') if q else None")
edit("if not u else '',slots","if not u and q else '',slots")
edit("    assert len(arr)==400","""        row=arr[-1]
        row.update(slice=j, pulse=int(f['pulse']), P=f['P'], P_float=pval, S=f['S'], npu0=int(r['npu0']), npu1=int(r['npu1']),
              isp_loss=int(r['isp_loss']), display_loss=int(r['display_loss']),npu0_requests=int(f['npu0']),npu1_requests=int(f['npu1']),
              **{prefix+f'cpu{i}_{field}':mat[j-1][f'cpu{i}_{field}'] for i in range(4) for field in ('inst','cycles') for prefix,mat in [('',orig),('base_',comp)]})
        row.update(**{k:orig[j-1][k] for k in orig[j-1] if k.endswith(('_targets','_ticks'))})
    hot=[v for v in arr if v['state'] in ('H0','H1')]
    out.update(hot_low=sum(v['low'] for v in hot),hot_n=len(hot),hot_gated=sum(v['gate'] for v in hot),hot_longest=max([streak(g) for phase,g in groupby(hot,key=lambda w:w['phase'])],default=0),
        hot_gate_us=sum(max(0,min(bounds[v['phase']],EPOCH+v['end_us']*US)-max(bounds[v['phase']-1],EPOCH+v['begin_us']*US)) for v in hot if v['gate'])/US,
        c0_data=sum(o['c0_total'] for o in arr),c0_b0=sum(o['c0_b0'] for o in arr),c0_b1=sum(o['c0_b1'] for o in arr))
    if q:
        out['hot_gate_us']=sum(max(0,min(bounds[i+1],EPOCH+v['end_us']*US)-max(bounds[i],EPOCH+v['begin_us']*US)) for v in arr if v['gate'] for i,st in enumerate(states) if st!='B')/US
    assert len(arr)==400""")
edit("if not u else '',\n       gate_time_us","if not u and q else '',\n       gate_time_us")
edit("    sc=load","""    for tx in trans:
        tx.update(early_recovery=int(tx['t3_us']<tx['t2_us']) if tx['t3_us']!='' and tx['t2_us']!='' else '',
                  total_effect_us=round(tx['t2_us']-tx['t0_us'],6) if tx['t2_us']!='' else '')
    sc=load""")
Path('results.py').write_text(x)
