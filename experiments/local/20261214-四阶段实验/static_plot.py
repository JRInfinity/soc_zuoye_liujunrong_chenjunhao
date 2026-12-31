"""Per-input plots for the four cadence choices on the held-out matrix."""
from figures import *
from devplot import NAMES,COL
from stage4s_check import MEDIUM
from stage3_check import C1,C2,FIX

def plot():
    data=[r for r in read('s4s_all_modes.csv') if r['group']=='unseen']
    assert len(data)==48
    labels={**NAMES,MEDIUM:'固定 36'}
    cols={**COL,MEDIUM:'#76518A'}
    g=Graph('04S-四种间隔的取舍','固定间隔与 CPU 反馈的性能取舍',
            '每行汇集 6 次实测，覆盖三组访问顺序与 RT、G 两种仲裁。颜色横线标出最小至最大值，小点代表各次运行，重合时会叠在一起。',h=1010)
    g.txt(69,183,'刷新率',21,DIM)
    g.txt(216,183,'间隔来源',21,DIM)
    g.txt(391,183,'两台 NPU 总块数',22,weight=600)
    g.txt(943,183,'CPU 低段数（共 340 段）',22,weight=600)
    g.txt(1530,183,'最慢核保留率',21,DIM,'end')
    g.txt(1530,216,'6 次中最低',19,DIM,'end')
    x=lambda a:391+325*a/50000
    z=lambda b:943+255*b/300
    for n in range(0,50001,10000):
        g.txt(x(n),222,'0' if n==0 else f'{n//10000}万',18,DIM,'middle')
        g.line(x(n),241,x(n),838)
    for n in range(0,301,60):
        g.txt(z(n),222,n,18,DIM,'middle')
        g.line(z(n),241,z(n),838)
    labels_order=(C1,C2,MEDIUM,FIX)
    for hi,hz in enumerate(('75','90')):
        y0=278+hi*310
        if hi:g.line(67,538,1533,538)
        g.txt(68,y0+110,hz+' Hz',27,weight=700)
        for j,mode in enumerate(labels_order):
            subgroup=[r for r in data if r['fps']==hz and r['mode']==mode]
            assert len(subgroup)==6 and all(r['passes']=='1' for r in subgroup)
            y=y0+j*68
            color=cols[mode]
            g.txt(217,y+8,labels[mode],23,color,weight=600)
            for field,pos,ann,lim in [('tiles',x,890,50000),('low_slices',z,1345,300)]:
                points=[int(r[field]) for r in subgroup]
                assert min(points)>=0 and max(points)<=lim
                g.line(pos(min(points)),y,pos(max(points)),y,color,3)
                for idx,p in enumerate(points):
                    g.dot(pos(p),y+(idx-2.5)*3,color,4.7)
                g.txt(ann,y+8,f'{min(points):,}–{max(points):,}',20,align='end')
            g.txt(1527,y+8,format(min(float(r['min_ipc']) for r in subgroup),'.2%'),22,align='end',weight=600)
    g.txt(68,892,'48 次均达到全窗和视频门槛。低段数单独统计每个 100 μs 内至少有一颗核保留率低于 90% 的情况。',23)
    g.finish('四分之一行相位，双 NPU 每块 256 周期，每次 34 ms。固定 36 仅按开发点平均发出速率选取，实际可发机会与双段确认有差异。')

if __name__=='__main__':plot()
