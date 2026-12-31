"""Counterfactual evidence for a real switching event in 4.3B."""
from graphics import *

def pulseplot():
    r=indexed(load(OUT/'43B/逐核反事实.csv'),'case','w','cpu')['V-B-t2750','100','3']
    a0,a1,b0,b1=(int(r[k]) for k in ('a0','a1','b0','b1'))
    require(a0==b0 and a1<b1 and a0<a1)
    p=Sheet(1490,1000,'4.3B    /    V-B-t2750    ·    CPU 3    ·    90 Hz',
            f'暂停前后相差 {b1-b0:,} 条指令，同窗对照只相差 {b1-a1:,} 条',
            'CPU 3 在有效窗里从流式访存转到计算。下面两条轨迹在 2,750 μs 前完全相同，只有 B 暂停两台 NPU 的新请求。')
    ax=lambda t:245+(t-2650)*5.25
    y=235
    p.text(55,y+24,'CPU 3 的状态',21,ink,weight=700)
    for l,u,co,tx in ((2650,2800,blue,'流式读写'),(2800,2860,purple,'寄存器计算')):
        p.box(ax(l),y,ax(u)-ax(l),36,co)
        p.text((ax(l)+ax(u))/2,y+26,tx,20,white,'middle',700)
    for t in [2650,2750,2760,2800,2860]:
        p.line(ax(t),y-6,ax(t),y+107,soft,1.4,'4 4')
        p.text(ax(t),y-17,f'{t:,}',18,soft,('end' if t==2750 else 'start' if t==2760 else 'middle'))
    p.text(55,y-17,'计量时间（μs）',18,soft)
    p.text(55,y+84,'测量时段',21,ink,weight=700)
    for l,u,c,txt in ((2650,2750,gray,'前 100 μs'),(2750,2760,ochre,'过渡'),(2760,2860,teal,'后 100 μs')):
        p.box(ax(l),y+55,ax(u)-ax(l),39,c)
        p.text((ax(l)+ax(u))/2,y+82,txt,19,white,'middle',700)
    p.text(1430,378,'切换位置按计划时刻绘制，跨窗分类依据实际标记。',18,soft,'end')
    p.line(55,407,1430,407)
    p.text(55,457,'窗口内提交指令数',24,ink,weight=700)
    start=380
    sx=lambda n:n/40000*820
    for i,(label,count,color) in enumerate((('共同前窗',a0,gray),('A    不暂停的后窗',a1,blue),('B    暂停两台的后窗',b1,teal))):
        h=492+i*65
        p.text(55,h+23,label,22,ink)
        p.box(start,h,sx(count),30,color)
        p.text(start+sx(count)+18,h+23,f'{count:,}',23,color,weight=700)
    p.line(start,479,start,665,soft,1.4)
    for i,(title,op,num,col,what) in enumerate((
        ('同一次运行的前后比较','E',b0,rust,'同时包含程序切换和暂停的作用'),
        ('同一时刻的两次运行比较','D',a1,teal,'测量暂停给 CPU 3 带来的恢复'))):
        x=55+i*710
        p.text(x,739,title,23,ink,weight=700)
        p.text(x,796,f'{op} = 1 − {num:,} / {b1:,} = {(1-num/b1)*100:.2f}%',32,col,weight=700)
        p.text(x,842,what,21,soft)
    p.foot('四核中，这次 E 最大的是 CPU 3。D 最大的是 CPU 0，恢复 4.73%。判断“保护哪一核”还要再检查选中核与实际受益核是否一致。',
           '来源为 4.3B 的 observations.csv。两条轨迹均保留视频与另外三颗 CPU 的访问，暂停从 2,750 μs 持续至 2,860 μs。')
    p.save('43B-自然加速与暂停收益')
