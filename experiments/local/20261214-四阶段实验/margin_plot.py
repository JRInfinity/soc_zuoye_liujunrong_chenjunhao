"""A measured request budget and exact window constraints for the longest observed stall."""
from figures import Graph,INK,DIM,GRID,BLUE,GOLD,TEAL,SOFT,BAD,PAPER
from auditlib import read,keyed


def plot():
    q=read('control_gap_detail.csv')
    assert [int(r['segment']) for r in q]==list(range(230,243))
    proof=keyed('control_gap_location.csv',('case','npu'))['original-original-rt','1']
    assert proof['uniquely_located']=='1' and float(proof['reported_us'])==432.141
    title='一次限速后，NPU 1 连续三个采样段没有完成新块'
    sub='75 Hz，原相位，视频优先，单段确认。第 232 段 CPU 3 等待比达到 1.143，下一段发出间隔从 64 增至 68 周期。'
    g=Graph('02C-一次长停顿的来历',title,sub,w=1640,h=1090)
    x=lambda j:296+102*j
    g.rect(x(3)-49,156,7*102-4,618,'#FEF4E5')
    g.txt(x(6),191,'连续 7 段保持在 68 周期',23,GOLD,'middle',600)
    g.txt(66,244,'段号',21,DIM)
    g.txt(66,294,'发出间隔（周期）',21,INK,weight=600)
    g.txt(66,355,'总机会',21,DIM)
    g.txt(66,396,'视频新请求',21,DIM)
    g.txt(66,463,'剩余机会',22,INK,weight=600)
    g.txt(66,496,'（含空闲）',19,DIM)
    g.txt(66,687,'NPU 0 完成块',21,INK,weight=600)
    g.txt(66,753,'NPU 1 完成块',21,INK,weight=600)
    for y in (315,418,642,708,774):g.line(65,y,1572,y)
    g.line(x(0)-49,615,x(12)+49,615,DIM,1.8)
    for j,r in enumerate(q):
        a=x(j)
        at_limit=int(r['period'])==68
        color=GOLD if at_limit else BLUE
        g.txt(a,244,r['segment'],22,DIM,'middle')
        g.txt(a,294,r['period'],25,color,'middle',700)
        g.txt(a,355,format(int(r['slots']),','),20,INK,'middle')
        g.txt(a,396,format(int(r['media']),','),20,DIM,'middle')
        val=int(r['slots_minus_video'])
        h=val*.73
        g.rect(a-28,615-h,56,h,color)
        g.txt(a,604-h,val,22,INK,'middle',600)
        for i,y in ((0,687),(1,753)):
            n=int(r['npu'+str(i)])
            if i==1 and 4<=j<=6:g.rect(a-49,715,98,54,'#FFE0D9')
            g.txt(a,y,n,25,BAD if n==0 else INK,'middle',700 if n==0 else 400)
        if j==2:g.line(a-28,253,a+28,253,BLUE,3)
    lo=x(3)
    hi=x(7)
    for a in (lo,hi):g.line(a,782,a,816,BAD,2)
    g.line(lo,812,hi,812,BAD,2)
    g.txt((lo+hi)/2,850,'第 233 段到第 237 段',21,BAD,'middle',600)
    g.txt(67,919,'NPU 1 最长无完成间隔为 432.141 μs',28,INK,weight=700)
    g.txt(67,970,'计数器直接给出时长。第 234 至 236 段连续为零，结合前后两个非零采样段，可把两次完成限定在 23.2 至 23.7 ms 内。',22,DIM)
    g.finish('剩余机会 = 总机会 − ISP 新写请求 − Display 新读请求。两台 NPU 共用剩余机会。分块可跨段，每块需 20 笔 DMA 和全部写响应。')


if __name__=='__main__':plot()
