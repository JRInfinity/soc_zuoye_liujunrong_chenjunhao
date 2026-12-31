"""From actual per-slice selections and reconstructed, cross-checked slot schedules."""
from figures import Graph,INK,DIM,GRID,BLUE,TEAL,GOLD,BAD,SOFT,PAPER,ZH
from auditlib import read,keyed
from stage1_check import PHASES


def plot():
    change=keyed('warm_divergence.csv',('phase',))
    gains=keyed('warm_feedback_paths.csv',('phase',))
    curves=read('warm_cumulative.csv')
    paper=Graph('01B-预热影响后续发出机会','预热改变了后续的 DMA 发出机会',
                '4 核、双 256 周期 NPU、75 Hz、单段确认。先预热 50 μs，再从零累计 G 相对 RT 多出的机会。',1600,1030)
    paper.txt(71,192,'累计发出机会差　G − RT（千次）',27,weight=700)
    for i,(col,note) in enumerate([(BLUE,'G 按自身规则预热'),(TEAL,'G 统一按 RT 预热')]):
        x0=868+i*349
        paper.line(x0,183,x0+64,183,col,4,'stroke-dasharray="10 5"' if i else '')
        paper.txt(x0+80,192,note,23,col,weight=600)
    for index,phase in enumerate(PHASES):
        rows=[r for r in curves if r['phase']==phase]
        assert [int(r['slice']) for r in rows]==list(range(1,341))
        miny,maxy=(-150000,150000)
        t,b=261,653
        left=145+730*index
        width=616
        x=lambda j:left+j*width/340
        y=lambda z:b-(float(z)-miny)/(maxy-miny)*(b-t)
        paper.txt(left,238,ZH[phase],26,weight=700)
        for tick in (-150,-100,-50,0,50,100,150):
            at=y(tick*1000)
            paper.line(left,at,left+width,at,DIM if tick==0 else GRID,1.5 if tick==0 else 1.2)
            paper.txt(left-15,at+7,('+' if tick>0 else '')+str(tick),20,DIM,'end')
        for j in (0,85,170,255,340):
            xx=x(j)
            paper.line(xx,t,xx,b,GRID)
            paper.txt(xx,b+33,f"{j/10:g}"+(' ms' if j==340 else ''),21,DIM,'middle')
        for col,name in ((BLUE,'native_G_minus_RT'),(TEAL,'common_G_minus_RT')):
            pts=[(x(0),y(0))]+[(x(j),y(r[name])) for j,r in enumerate(rows,1)]
            assert all(t<=p[1]<=b for p in pts)
            paper.path(pts,col,3.8,'stroke-dasharray="11 4"' if col==TEAL else '')
            paper.dot(*pts[-1],col,5.8)
        dg=change[phase]
        start=int(dg['first_changed_decision_slice'])
        mark=x(start)
        paper.line(mark,t,mark,b,GOLD,1.7,'stroke-dasharray="6 4"')
        paper.txt(left+width,238,f"首次决定不同　{start/10:g} ms",21,GOLD,'end')
        paper.txt(left,750,'G 的预热规则',22,DIM)
        paper.txt(left+392,750,'最终机会差',22,DIM,'end')
        paper.txt(left+width,750,'最终完成块差',22,DIM,'end')
        paper.line(left,763,left+width,763)
        for j,(method,name,col) in enumerate([('自身规则','native_G_minus_RT',BLUE),('统一 RT','common_G_minus_RT',TEAL)]):
            a=812+58*j
            paper.txt(left,a,method,23,col,weight=600)
            value=int(rows[-1][name])
            paper.txt(left+392,a,f"{value:+,}",26,INK,'end',700)
            paper.txt(left+width,a,f"{int(gains[phase][name]):+,}",26,INK,'end',700)
        assert gains[phase]['pass_all']=='1'
    paper.finish('橙色竖线标出两种预热下 G 第一次作出不同调整的时间。RT 参照保持相同。发出机会属于四台 DMA 设备，CPU 访存另走缓存。')
    return paper


if __name__=='__main__':plot()
