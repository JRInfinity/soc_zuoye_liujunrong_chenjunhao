"""A 2-by-2 comparison for each of the four workload and arbitration settings."""
from itertools import product
from auditlib import read,keyed
from figures import Graph,INK,BLUE,TEAL,GOLD,SOFT,DIM,GRID,ZH,SHORT
from stage1_check import PHASES,R,G


def signed(v):
    return (f'+{v:,}' if v>0 else f'{v:,}').replace('-','−')


def plot():
    a=keyed('switch_paths.csv',('phase','policy','metric'))
    tested=[r for r in read('switch_pairs.csv') if r['vary']=='roi']
    assert len(tested)==8
    points=[a[ph,p,'tiles'] for ph,p in product(PHASES,(R,G))]
    for record in points:
        assert record['passed_all']=='1'
    g=Graph('04E-分开预热和计量','预热与计量分别改变 NPU 的输出时序',
            '每行是一次配对。保持预热方式一致，只把计量期新开始的块从整块就绪改成按行就绪。四组均为 75 Hz、256 周期、单段确认。',w=1680,h=1100)
    g.txt(68,200,'相位及仲裁',22,DIM)
    g.txt(345,200,'预热 50 μs',22,DIM,'middle')
    g.txt(534,200,'计量 34 ms 内的 NPU 合计完成块数',23,INK,weight=600)
    g.rect(994,180,28,18,BLUE)
    g.txt(1032,197,'整块',20,DIM)
    g.rect(1127,180,28,18,TEAL)
    g.txt(1165,197,'按行',20,DIM)
    g.txt(1390,200,'只改计量',22,DIM,'end')
    g.txt(1600,200,'只改预热¹',22,DIM,'end')
    span=500
    den=max(20_000,max(int(t[v]) for t in points for v in ('BB','BR','RB','RR')))
    for i,r in enumerate(points):
        y0=228+i*181
        if i%2==0:g.rect(64,y0,1550,180,SOFT)
        g.line(64,y0,1614,y0)
        g.txt(76,y0+83,ZH[r['phase']],23,INK,weight=600)
        g.txt(76,y0+116,SHORT[r['policy']],23,DIM)
        for j,(warm,u,v) in enumerate((('整块','BB','BR'),('按行','RB','RR'))):
            yc=y0+48+85*j
            if j:g.line(260,y0+90,1428,y0+90)
            g.txt(345,yc+7,warm,23,INK,'middle')
            for k,mode in enumerate((u,v)):
                n=int(r[mode])
                y=yc+(-17 if not k else 15)
                g.txt(464,y+7,mode,18,DIM,'end')
                g.rect(491,y-9,span*n/den,18,(BLUE,TEAL)[k])
                g.txt(1119,y+7,format(n,','),21,INK,'end',600)
            delta=int(r[v])-int(r[u])
            assert delta==int(r['roi_if_warm_'+u[0]])
            g.txt(1352,yc+7,signed(delta),24,INK,'end',600)
        g.txt(1584,y0+97,signed(int(r['warm_if_roi_B'])),26,GOLD,'end',600)
    g.line(65,951,1613,951)
    equal=sum(int(r['same_roi_selections']) for r in tested)
    g.txt(68,995,f'{equal} / 8 对在只改计量时取得相同的发出选择校验值。每块在它开始计算时确定就绪方式，跨界时保留原来的方式。',22,INK)
    g.finish('B 表示整块，R 表示按行。首字母为预热，次字母为计量。差额单位为块，按行减整块。¹ 计量固定为整块时的预热差额，等于 RB − BB。')


if __name__=='__main__':plot()
