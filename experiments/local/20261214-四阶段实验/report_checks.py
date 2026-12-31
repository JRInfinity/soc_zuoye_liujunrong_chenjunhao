"""Validate public Markdown tables against the numbers that generated the figures."""
from auditlib import ROOT,read,keyed,write,eq
from catalog import all_items
from collections import Counter
from statistics import median


def check():
    tests=[]
    def document(pattern):
        file,=ROOT.glob(pattern)
        return file
    def want(pattern,source,key,*items):
        path=document(pattern)
        lines=path.read_text(encoding='utf8').splitlines()
        target='| '+' | '.join(str(t) for t in items)+' |'
        assert lines.count(target)==1,(path.name,key,target)
        tests.append(dict(report=path.name,line=lines.index(target)+1,source=source,key=key,fields=len(items),checked=1))
    all_rows=all_items()
    full={(x['stage'],x['case']):x for x in all_rows}
    assert len(full)==247
    mix=[r for r in all_rows if r['origin']=='新仿真']
    assert len(mix)==243 and sum(r['ok']=='通过' for r in mix)==236
    assert all(r['ipc']>=0.9 for r in mix)
    for (stage,case),r in full.items():
        if stage!='3':continue
        names={'单段确认':'C1','双段确认':'C2','固定 24':'固定 24'}
        want('03-*.md','s3_results + dram_thresholds',case,r['ph']+' '+r['pol'],names[r['ctl']],
             f"{r['n0']:,} + {r['n1']:,}",f"{r['total']:,}",f"{r['gap']:.3f}",f"{r['ipc']:.2%}",f"{r['worst_slice_ipc']:.2%}",r['low_slices'])
    for a in read('s4a_pairs.csv'):
        l,r=full['4A',a['left']],full['4A',a['right']]
        meta=[l['fps']]
        if l['seed']:meta.append(l['seed'])
        want('04A-*.md','s4a_pairs',a['left'],*meta,l['pol'],f"{l['total']:,} → {r['total']:,}",
             f"{r['total']/l['total']-1:+.2%}",f"{l['gap']:.3f} → {r['gap']:.3f}",
             f"{l['ipc']:.2%} → {r['ipc']:.2%}",f"{l['low_slices']} → {r['low_slices']}")
    modes=read('s4s_all_modes.csv')
    view=keyed('dram_group_rates.csv',('group','mode','source'))
    for tag,label in (('confirm1','C1 单段确认'),('confirm2','C2 双段确认'),('fixed36','固定 36'),('fixed24','固定 24')):
        cases=[q for q in modes if q['mode']==tag and q['group']=='unseen']
        n=len(cases)
        assert n==12 and all(int(q['passes']) for q in cases)
        throughput=sum(int(q['tiles']) for q in cases)/(n*34)
        maxgap=max(float(q['max_gap_us']) for q in cases)
        minimum=min(float(q['min_ipc']) for q in cases)
        lows=sum(int(q['low_slices']) for q in cases)
        ref=view['unseen',tag,'mixed']
        eq(ref['tile_rate'],throughput)
        eq(ref['min_cpu_ratio'],minimum)
        assert int(ref['low_slices'])==lows
        fmt=(f'{throughput:,.2f}',f'{maxgap:.3f}',f'{minimum:.2%}')
        rate=f'{lows/(n*340):.2%}'
        want('04S-*.md','s4s_all_modes + dram_group_rates',tag,label,'12 / 12',*fmt,f'{lows:,}',rate)
        want('README.md','s4s_all_modes + dram_group_rates',tag,label,*fmt,rate)
    changes=keyed('dram_core_changes.csv',('c1','cpu'))
    for i in range(4):
        t=changes['hold-f90-c256-s2-rt-confirm1',str(i)]
        who='追逐' if i in (0,2) else '流式'
        d=int(t['read_c1_bytes'])-int(t['read_c2_bytes'])
        want('02B-*.md','dram_core_changes',f"seed2-cpu{i}",f'CPU {i} {who}',f"{int(t['inst_c1']):,} 条",
             f"{int(t['inst_c2']):,} 条",f"−{d:,}",('L1D 读缺失' if not i else '')+f"等待增加 {float(t['L1D_delta_ns']):.3f} ns")
    mem=keyed('dram_sources.csv',('stage','case'))
    for i in range(4):
        name=f'cpu{i}_rd_bytes'
        a,b=[int(mem['2',p+'-original-rt'][name])/1e6 for p in ('original','swapped')]
        label='追逐' if i%2==0 else '流式'
        want('02D-*.md','dram_sources',name,f'CPU {i}',label,f'{a:.3f} MB',f'{b:.3f} MB','流式' if label=='追逐' else '追逐')
    overlap=keyed('dram_wait_summary.csv',('group','mode'))
    for f,lab in [('high_and_low','等待超限且有核进度低'),('high_only','等待超限但四核进度都达到 90%'),
                  ('low_only','等待未超限但有核进度低'),('neither','两种现象都没有'),('segments','合计')]:
        want('02D-*.md','dram_wait_summary',f,lab,*[f"{int(overlap['unseen',tag][f]):,}" for tag in ('confirm1','confirm2')])
    stage=keyed('control_exact_90_by_stage.csv',('stage',))
    selected={'3':'3　控制改动','4A':'4A　留出和回归','4S':'4S　静态控制','3B':'3B　等机会'}
    for k,lab in [*selected.items(),('rest','其他七个混跑批次'),('all','**含历史复用合计**')]:
        see=[r for s,r in stage.items() if k=='all' or (k=='rest' and s not in selected) or k==s]
        f=('cases','segments','equal_core_slices','removed_core_slices','removed_low_slices')
        vals=[format(sum(int(r[c]) for r in see),',') for c in f]
        want('02F-*.md','control_exact_90_by_stage',k,lab,*([f'**{t}**' for t in vals] if k=='all' else vals))
    long_start=[q for q in read('control_gap_detail.csv') if 233<=int(q['segment'])<=239]
    assert len(long_start)==7 and all(int(q['period'])==68 for q in long_start)
    assert [sum(int(r[t]) for r in long_start) for t in ('slots','media','slots_minus_video')]==[10294,10204,90]
    assert all(int(r['npu1'])==0 for r in long_start[1:4])
    assert round(full['2','original-original-rt']['gap'],3)==432.141
    sign=lambda n:(f'{n:+,}'.replace('-','−') if n else '0')
    short=lambda x:x.replace('原相位','原')
    from auditlib import tiles
    long=keyed('s4b_results.csv',('case','window'))
    for k,r in full.items():
        if k[0]=='4B':
            v,w=[tiles(long[k[1],window]) for window in ('first34','last34')]
            want('04B-*.md','s4b_results',k[1],short(r['ph']),r['pol'],'C1' if '单段' in r['ctl'] else 'C2',
                 f'{v:,}',f'{w:,}',f"{r['total']:,}",f"{r['ipc']:.2%}",r['low_slices'],f"{r['gap']:.3f}")
    for r in read('control_rejected_cases.csv'):
        label=r['design'].replace('common_','统一预热，').replace('native_','各自预热，').replace('_tape',' 轨迹')
        label=label.replace('live','实时反馈').replace('reordered','G，原序对照重排')
        want('验收未通过*.md','control_rejected_cases',r['case'],r['stage'],label,f"{float(r['failed_min_ipc']):.2%}",
             r['isp_loss'],r['display_loss'],*[sign(int(r[f])) for f in ('delta_slots','delta_media','delta_tiles')])
    for r in read('warm_results.csv'):
        if r['track']!='live' or r['policy']=='slack4':continue
        c=full['1B',r['case']]
        name='RT' if r['policy']=='rt' else ('G 统一' if r['warmup']=='common' else 'G 自身')
        want('01B-*.md','warm_results',r['case'],short(c['ph']),name,f"{c['slots']:,}",f"{c['n0']:,} / {c['n1']:,}",
             f"{c['total']:,}",f"{c['gap']:.3f}",f"{c['ipc']:.2%}",c['low_slices'])
    count=lambda r:f"{r['n0']:,} / {r['n1']:,}"
    spread=lambda r:abs(r['n0']-r['n1'])
    for r in read('rr_results.csv'):
        a,b=full['1B',r['source_case']],full['1C',r['case']]
        label=b['ph']+'、'+('RT' if r['track']=='rt' else 'G')
        want('01C-*.md','rr_results + warm_results',r['case'],label,count(a),count(b),f'{spread(a)} → {spread(b)}',
             sign(b['total']-a['total']),format(int(r['rr_reassignments']),','))
    for ph in ('original','half'):
        for tag in ('rt','guard1024'):
            compare={x['policy']:full['1',x['case']] for x in read('s1_results.csv') if x['case'].startswith(('A-','B-'))
                     and x['phase']==ph and x['track']==tag}
            a,b=compare['rt'],compare['guard1024']
            want('01-*.md','s1_results',a['case'],a['ph'],'RT' if tag=='rt' else 'G',format(a['slots'],','),
                 format(a['total'],','),format(b['total'],','),sign(b['total']-a['total']),f"{a['gap']:.3f} μs",f"{b['gap']:.3f} μs")
            f=ph+'-'+tag
            label=a['ph']+' '+('RT' if tag=='rt' else 'G')
            bb,br,rb,rr=[full['4E',f+'-'+m]['total'] for m in ('BB','BR','RB','RR')]
            want('04E-*.md','switch_results',f,label,*[format(v,',') for v in (bb,br,rb,rr)],sign(rb-bb),f'{sign(br-bb)} / {sign(rr-rb)}')
            x,y,z=[full['4C','c256-'+grain+'-'+f+'-'+m] for grain,m in [('block','confirm1'),('row','replay'),('row','confirm1')]]
            assert x['total']==bb and z['total']==rr
            want('04D-*.md','gran_results',f,label,sign(y['total']-bb),sign(rr-y['total']),sign(rr-bb))
            if f=='original-rt':
                for title,h in zip(('整块闭环','按行，回放整块的间隔','按行，使用实时反馈'),(x,y,z),strict=True):
                    want('04D-*.md','gran_results',h['case'],title,*[format(h[q],',') for q in ('slots','n0','n1','total')],
                         f"{h['gap']:.3f}",f"{h['ipc']:.2%}",h['low_slices'])
    assert len(tests)==95,len(tests)
    write('control_report_audit.csv',tests)
    print('Published rows reconciled:',len(tests),'in',len({t['report'] for t in tests}),'reports')
    return tests


if __name__=='__main__':
    if not __debug__:raise RuntimeError('No -O')
    check()
