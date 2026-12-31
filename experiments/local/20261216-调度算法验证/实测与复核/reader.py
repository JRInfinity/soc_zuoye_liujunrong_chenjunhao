"""Create a self-contained local evidence reader from measured tables. No remote assets or simulated inputs."""
import json
from checks import *
from graphics import label

def create_dataset():
    tabs=[]
    sources={'41':[load('41/summary.csv'),load('41/low_masks.csv'),load('41/governor_tracks.csv')],
             '42D':[load('42D/summary.csv'),load('42D/low_masks.csv'),
                    load('42D/governor_tracks.csv')+load('42D/sample_tracks.csv')]}
    if (IN/'42V/summary.csv').is_file():
        sources['42V']=[load('42V/summary.csv'),load('42V/low_masks.csv'),load('42V/feedback_tracks.csv')]
    if (IN/'42M/summary.csv').is_file():
        sources['42M']=[load('42M/summary.csv'),load('42M/low_masks.csv'),load('42M/feedback_tracks.csv')]
    import reader_gates
    reader_gates.test()
    extra=reader_gates.additional(sources)
    per_case={}
    paths=indexed(load(OUT/'各例原件与分母位置.csv'),'stage','case')
    for source,(summary,masks,tracks) in sources.items():
        masks=indexed(masks,'case')
        tracks=indexed(tracks,'case')
        for r in summary:
            k=r['case']
            if r['mode']=='cpu-only':continue
            require(k not in per_case,'duplicate case',k)
            mask=masks[k]['low_mask']
            t=tracks.get(k,{})
            freq=int(r.get('sample_us') or 100)
            if 'period_code' in t:
                periods=t['period_code']
            elif 'periods' in t:
                periods=''.join(format((int(v)-8)//4,'x') for v in t['periods'].split('|'))
            elif r['mode'].startswith('fixed'):
                periods=format((int(r['mode'][5:])-8)//4,'x')*(40000//freq)
            elif k in extra:
                periods='4'*400
            else:raise ValueError(k)
            require(len(mask)==400 and len(periods)==40000//freq)
            per_case[k]=dict(source=source,base=r['base_case'],mask=mask,per=periods,s=freq,
                  folder=paths[source,k]['actual_folder'],baseFolder=paths[source,k]['base_folder'],
                  origin=paths[source,k]['actual_stage']+' / '+paths[source,k]['actual_case'],
                  inst=[int(r[f'cpu{i}_inst']) for i in range(4)],binst=[int(r[f'base_cpu{i}_inst']) for i in range(4)],
                  due=[int(r[f'{d}_due'])for d in ('isp','display')],run=r['run'])
            if k in extra:
                per_case[k].update(extra[k])
    def row(z,cadence=False):
        k=z['case']
        row=dict(k=k,title=label(z['mode']),mode=z['mode'],hz=int(z['hz']),phase=int(z['phase_us']),
              cpu=[float(z[f'r{i}']) for i in range(4)],core=int(z['worst_core']),ratio=float(z['rmin']),
              low=int(z['low']),long=int(z['longest']),masksum=[int(z[f'low{i}']) for i in range(4)],
              gap=float(z['gap']),gaps=[float(z[f'gap{i}']) for i in range(2)],
              tile=int(z['tiles']),npu=[int(z[f'tiles{i}']) for i in range(2)],
              lost=[int(z[f'{name}_loss']) for name in ('isp','display')],passmain=int(z['primary']),
              slot=int(z['slots']),grant=int(z['grants']))
        if cadence:row['title']+=f" · {z['sample_us']} μs"
        require(sum(v!='0' for v in per_case[k]['mask'])==row['low'] and sum(row['npu'])==row['tile'])
        return row
    def add(id,title,detail,doc,source,conditions):
        chapter='s'+doc.split('-')[0].replace('.','').lower()
        tabs.append(dict(id=id,title=title,detail=detail,doc=doc,chapter=chapter,source=source,
                         choices=[dict(title=q,rows=rs) for q,rs in conditions]))
    items=load(OUT/'42D/同条件含固定对照.csv')
    modes=['fixed24','fixed28','fixed32','fixed36','fixed40','c1','c2','c3p4','c3p8','c3ref','c3guard']
    ordered=lambda w:[row(r) for r in sorted(items,key=lambda x:modes.index(x['mode'])) if int(r['phase_us'])==w]
    add('41','动态负载与 C3','核 1、3 同步在寄存器计算和流式读写间切换。C3 的严重阈值取自开发组，另列 1.30 和样本数量对照。',
        '4.2D-快速限速与采样周期.md','复算/42D/同条件含固定对照.csv',
        [(f'{w:,} μs 切换 · 75 Hz',ordered(w)) for w in (100,500,5000)])
    cad=load(OUT/'42D/反馈周期敏感性.csv')
    add('42D','采样节拍','策略名后的数字是读反馈的间隔。所有低段都以同一 100 μs 窗口离线计算，三种采样节拍使用相同的 CPU 验收标准。',
        '4.2D-快速限速与采样周期.md','复算/42D/反馈周期敏感性.csv',
        [(f'{w} μs 切换 · 75 Hz', [row(z,True) for z in cad if int(z['phase_us'])==w])for w in (100,500)])
    if '42V' in sources:
        conditions=[]
        for key,values in sorted(group(load(OUT/'42V/逐例指标.csv'),'condition').items()):
            seed,kind,hz=key.split('-')
            des='同步错位' if kind=='S' else '异步切换'
            conditions.append((f'种子 {seed.upper()} · {des} · {hz} Hz',
                [row(r) for r in sorted(values,key=lambda z:modes.index(z['mode']))]))
        add('42V','独立输入','核 1 首次在 50 μs 进入访存，核 3 在同步和异步两组分别为 50 或 300 μs，之后各自每 500 μs 切换。',
            '4.2V-独立输入验证.md','复算/42V/逐例指标.csv',conditions)
    if '42M' in sources:
        aligned=load(OUT/'42M/计数闭环与既有对照.csv')
        order=modes[:5]+['c2','matched_c2','c3p8','matched_c3p8','c3ref','matched_c3ref']
        controls=[]
        for w in (100,500,5000):
            samples=[]
            for q in sorted((r for r in aligned if r['mode'] in order and int(r['phase_us'])==w),key=lambda r:order.index(r['mode'])):
                item=row(q)
                if q['mode'].startswith('matched_'):item['title']='匹配 '+label(q['mode'][8:])
                elif not q['mode'].startswith('fixed'):item['title']='原 '+item['title']
                samples.append(item)
            require(len(samples)==11)
            controls.append((f'{w:,} μs 切换 · 75 Hz',samples))
        add('42M','计数口径','原方案用当段新增读缺失数，匹配方案用同一段累计等待对应的目标数。每一项都在 gem5 中实际运行，控制动作会改变后续访存。',
            '4.2M-等待统计和真实闭环.md','复算/42M/计数闭环与既有对照.csv',controls)
    reader_gates.append_tabs(add,row,extra)
    require(all(t['choices'] and all(c['rows'] for c in t['choices']) for t in tabs))
    return dict(tabs=tabs,runs=per_case)

def build():
    dataset=create_dataset()
    data=json.dumps(dataset,ensure_ascii=False,allow_nan=False,separators=(',',':')).replace('<','\\u003c')
    template=(HERE/'inputs'/'reader.html').read_text(encoding='utf-8-sig')
    require(template.count('__EXPERIMENTS__')==1)
    out=template.replace('__EXPERIMENTS__',data)
    target=HERE/'实验结果查询.html'
    target.write_bytes(out.replace('\r\n','\n').encode())
    print('Reader cases',len(dataset['runs']),'tabs',len(dataset['tabs']))
if __name__=='__main__':build()
