"""Measured C4 performance and its paired pause-only controls for the held-out group."""
from graphics import *
from c4 import HELD

def compare():
    data=[r for r in load(OUT/'43C/逐例指标.csv') if r['condition'] in HELD]
    roles=group(data,'mode')
    a=Sheet(1600,1230,'4.3C    /    新输入    ·    共同达标的策略',
        '固定 28 周期的完成量略高，CPU 低速段更少',
        '8 组各计 40 ms。每组的四颗核全窗均保留至少 90%，视频无损，且低速段不多于 40 / 400。')
    cols=[(55,'策略'),(365,'两台 NPU 完成分块之和  ↑'),(950,'CPU 低速段总数  ↓'),(1482,'最长空档  ↓')]
    for j,(x,s) in enumerate(cols):a.text(x,215,s,23,ink,'middle' if j==3 else 'start',700)
    a.line(55,236,1545,236)
    modes=['fixed28','p2000','p1000','demand','p500','alert','fixed32']
    names=['固定 28 周期','每 2 ms 探测','每 1 ms 探测','按需 / 混合','每 0.5 ms 探测','告警直接限速','固定 32 周期']
    points={}
    for j,(k,name) in enumerate(zip(modes,names)):
        xs=roles[k];require(len(xs)==8 and all(s['target']=='1' for s in xs))
        y=278+59*j
        if not j:a.box(50,y-34,1500,56,'#E6F4F0')
        col=teal if j==0 else blue if k.startswith('p') or k=='demand' else gray
        nt=sum(int(s['tiles']) for s in xs);nl=sum(int(s['low']) for s in xs);gap=max(float(s['gap']) for s in xs)
        points[k]=(nt,nl,gap)
        a.text(61,y,name,23,ink,weight=700 if j==0 else 400)
        a.box(365,y-18,nt/320000*395,18,col)
        a.text(885,y,f'{nt:,}',23,col,'end',700)
        a.box(950,y-18,nl*1.45,18,ochre)
        a.text(1315,y,nl,23,ink,'end')
        a.text(1530,y,f'{gap:.3f} μs',23,ink,'end')
    require(points['fixed28'][:2]==(314859,65) and points['p2000'][:2]==(313018,192))
    a.line(55,689,1545,689)
    a.text(55,737,'每 2 ms 探测相对固定 28 的变化',27,ink,weight=700)
    a.text(595,737,'3 组多完成了分块，8 组的低速段都增加',23,soft)
    detail=indexed([r for r in load(OUT/'43C/同输入逐项配对.csv') if r['mode']=='p2000' and r['ref']=='fixed28'],'condition')
    for j,i in enumerate(HELD):
        r=detail[i];x=150+j*184
        nt=int(r['delta']);nl=int(r['delta_low'])
        c=teal if nt>0 else rust
        ht=abs(nt)*.029
        a.box(x-31,921-ht if nt>0 else 921,62,ht,c)
        a.line(x-91,921,x+91,921,grid,1.5)
        a.text(x,921-ht-11 if nt>0 else 921+ht+26,f'{nt:+,}',22,c,'middle',700)
        a.text(x,1069,i,22,ink,'middle',700)
        a.text(x,1112,f'{nl:+} 低段',21,ochre,'middle')
    a.foot('c、d 对应两条未参与选参的指针链。S 为同步切换，A 为错开 250 μs，末尾是视频刷新率。空档为任一台 NPU 最久无分块完成的时间。',
           '按需和混合各实跑一次，主测中两者的控制时刻、每步结果和成本对照完全相同。图中只列一次。详细计数见同输入逐项配对表。')
    a.save('43C-闭环和固定档')

def costs():
    full=[r for r in load(OUT/'43C/探测与动作贡献拆分.csv') if r['input'] in HELD]
    groups=group(full,'mode')
    hold=indexed([r for r in load(OUT/'43C/冷却时距与起始档位.csv') if r['stage']=='held'],'mode')
    a=Sheet(1570,990,'4.3C    /    探测成本    ·    8 组 × 40 ms',
            '只暂停 NPU 就能减少低速段，也会损失吞吐',
            '从固定 24 周期出发。第一步只按同一时间表暂停两台 NPU，第二步再执行在线改档。两步都在 gem5 中实跑。')
    a.text(55,212,'相对固定 24 的分块损失',25,ink,weight=700)
    a.box(564,194,28,18,ochre);a.text(605,211,'只暂停',21)
    a.box(762,194,28,18,blue);a.text(803,211,'暂停后改档的额外影响',21)
    a.text(1509,212,'减少的低速段',23,ink,'end',700)
    a.line(55,232,1515,232)
    spec=[('p500','每 0.5 ms'),('p1000','每 1 ms'),('p2000','每 2 ms'),('demand','按需 / 混合')]
    for i,(m,name) in enumerate(spec):
        y=279+i*99
        v=groups[m]
        def tot(f):return -sum(int(r[f]) for r in v)
        b,d=tot('tiles_probe'),tot('tiles_action')
        q,e=tot('low_probe'),tot('low_action')
        k=.0060;x=285
        a.text(55,y,name,24,ink,weight=700)
        a.text(55,y+30,'暂停占 '+str(int(float(hold[m]['masked_pct'])))+'%',20,soft)
        a.box(x,y-15,b*k,21,ochre);a.box(x+b*k,y-15,d*k,21,blue)
        a.text(1198,y+3,f'{b+d:,}',23,ink,'end',700)
        a.text(x,y+39,f'暂停少完成 {b:,} 块',21,ochre)
        a.text(x+340,y+39,f'改档再少完成 {d:,} 块',21,blue)
        a.text(1506,y,f'{q} + {e} = {q+e}',23,ink,'end')
    a.line(55,670,1515,670)
    a.text(55,719,'按需与每 1 ms 探测的时间分配',25,ink,weight=700)
    for i,(m,name) in enumerate([('p1000','每 1 ms'),('demand','按需')]):
        row=hold[m];y=778+i*76
        a.text(55,y,name,22)
        x=285;w=930
        for v,c,k in [('masked_us',ochre,'暂停'),('slow_us',blue,'32 周期'),('normal_us',gray,'24 周期')]:
            width=w*int(row[v])/int(row['total_us'])
            a.box(x,y-13,width,18,c);x+=width
        a.text(1510,y,'共 '+row['starts']+' 次',22,ink,'end')
        a.text(285,y+34,'暂停 6.0%',20,ochre)
        a.text(528,y+34,f"32 周期  {float(row['on32_pct']):.1f}%",20,blue)
        a.text(915,y+34,f"24 周期  {100*int(row['normal_us'])/int(row['total_us']):.1f}%",20,soft)
    a.foot('固定 24 周期共完成 410,096 块，累计 449 个低速段。图中以正数表示损失量和减少量。计入过渡等待与测量时间，改档含所有后续影响。',
           '按需回放复用了在线暂停的时刻与长度，运行中保持 24 周期。它只用于计算代价，部署时无法提前获知这些时刻。')
    a.save('43C-暂停和改档成本')

if __name__=='__main__':
    compare()
    costs()
