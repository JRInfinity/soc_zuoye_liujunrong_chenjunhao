"""Measured C2/C3 boundaries. All reported risks use the identical 100 us evaluation grid."""
from graphics import *
from compare import LEVELS

def sampling():
    rows=load(OUT/'42D/反馈周期敏感性.csv')
    groups=indexed(rows,'phase_us','sample_us','mode')
    require(len(rows)==18 and sum(int(r['primary']) for r in rows if r['phase_us']=='100')==1)
    p=Sheet(1710,1100,'4.2D    /    反馈间隔与调节步长     ·     开发输入',
            '快速切换时，九个组合中只有一个守住了四核全窗门槛',
            '九个组合是三种控制器与三种采样间隔的交叉。每一格来自 40 ms 实跑，低段都按 100 μs 判断，便于跨列比较。')
    for j,s in enumerate((50,100,200)):
        x=310+j*456
        p.text(x+194,218,f'每 {s} μs 读一次反馈',25,blue,'middle',700)
        for pos,field in [(25,'最慢核'),(121,'低段'),(221,'完成块'),(352,'反向')]:
            p.text(x+pos,263,field,19,soft,'middle')
        p.line(x-30,282,x+399,282,ink)
    p.text(55,263,'每种状态时长',21,soft)
    for i,w in enumerate((500,100)):
        y0=350+330*i
        p.text(55,y0,f'{w} μs',29,ink,weight=700)
        p.text(55,y0+42,'切换一次',18,soft)
        for k,m in enumerate(('c2','c3p4','c3p8')):
            y=y0+k*90
            p.text(188,y,label(m),22,ink,weight=700)
            for j,s in enumerate((50,100,200)):
                r=groups[str(w),str(s),m]
                x=310+j*456
                ok=int(r['primary'])
                feasible=int(r['target'])
                low=int(r['low'])
                total=int(r['tiles'])
                tone='#FCEBE9' if not ok else '#E3F3EF' if feasible else '#F1F4F6'
                p.box(x-30,y-40,429,76,tone)
                p.text(x+25,y,f"{float(r['rmin']):.2%}",21,ink if ok else rust,'middle',700 if not ok else 400)
                p.text(x+121,y,str(low),21,teal if low<=40 else rust,'middle',700)
                p.text(x+221,y,f'{total:,}',21,ink,'middle',700)
                p.text(x+352,y,r['reverse'],21,soft,'middle')
                p.box(x+165,y+15,114,7,'#D3DFE3')
                p.box(x+165,y+15,114*total/80000,7,blue)
                if w==100 and m=='c3p8' and s==100:p.box(x-30,y-40,6,76,teal)
    y=950
    for x,txt,color,hue in [(55,'两项都通过','#E3F3EF',teal),(396,'只通过全窗','#F1F4F6',soft),(740,'全窗未通过','#FCEBE9',rust)]:
        p.box(x,y-21,29,25,color)
        p.text(x+43,y,txt,21,hue,weight=700)
    p.text(1138,y,'蓝条按完成块数从 0 到 80,000 缩放',20,soft)
    p.foot('全窗要求逐核 IPC 保留率至少 90%，两路视频零丢行。短时目标要求 400 段中低段不超过 40 段。反向次数忽略中间不调节的段。',
           '采样间隔变化还会改变连续确认的等待和单位时间内允许的调节次数。C3 使用冻结阈值 5.349676，1.30 的附加对照未放入九项主比较。')
    p.save('42D-采样间隔与控制步长')

def validation():
    rows=load(OUT/'42V/逐例指标.csv')
    lookup=indexed(rows,'condition','mode')
    modes=('fixed24','fixed28','fixed32','fixed36','fixed40','c1','c2','c3p4','c3p8')
    inputs=['-'.join(k) for k in it.product('ab','SA',('75','90'))]
    require(set(lookup)==set(it.product(inputs,modes)))
    total=sum(int(z['primary']) for z in rows)
    protect=sum(int(z['target']) for z in rows)
    p=Sheet(1770,1120,'4.2V    /    新指针顺序、相位错位与视频负载     ·     72 次混跑',
        f'全窗通过 {total} 次，加入短时要求后剩下 {protect} 次',
        '每格为 400 个观察段中的低段数。任一颗核在 100 μs 内的 IPC 低于同条件无 DMA 时的 90%，便计入一段。')
    x0=208; step=129
    for m,txt in enumerate(('种子 A · 同步','种子 A · 异步','种子 B · 同步','种子 B · 异步')):
        x=x0+step*(2*m+1)
        p.text(x,210,txt,23,blue,'middle',700)
        p.line(x-step+5,227,x+step-5,227)
    for i in range(8):
        p.text(x0+(i+.5)*step,260,('75','90')[i%2]+' Hz',20,soft,'middle')
    xs=(1312,1444,1624)
    for x,title,unit in zip(xs,('全窗通过','两项均过','NPU 完成块'),('共 8 例','共 8 例','全部 8 例均值')):
        p.text(x,210,title,22,ink,'middle',700)
        p.text(x,259,unit,19,soft,'middle')
    for i,mode in enumerate(modes):
        rs=[lookup[c,mode] for c in inputs]
        y=283+i*70+int(i>=5)*20
        if i==5:p.line(55,y-12,1715,y-12,grid,1.6)
        p.text(55,y+40,label(mode),24,ink,weight=700)
        for j,q in enumerate(rs):
            pri,sec,low=[int(q[k]) for k in ('primary','target','low')]
            require(sec==int(pri and low<=40))
            hue,bg,prefix=(teal,'#DBEFE8','') if sec else (ochre,'#FDEBD3','') if pri else (rust,'#FCE2DD','× ')
            x=x0+j*step
            p.box(x+4,y,step-8,61,bg)
            p.text(x+step*.5,y+40,prefix+str(low),25,hue,'middle',700)
        for x,f in zip(xs[:2],('primary','target')):
            val=sum(int(q[f]) for q in rs)
            p.text(x,y+40,f'{val} / 8',23,teal if val==8 else ink,'middle',700)
        avg=mean(int(r['tiles']) for r in rs)
        p.text(xs[2],y+40,f'{avg:,.0f}',24,ink,'middle',700)
    legend=[(55,teal,'全窗通过且低段 ≤ 40'),(440,ochre,'全窗通过，低段 > 40')]
    if total<len(rows):legend.append((825,rust,'× 全窗未通过'))
    for x,col,desc in legend:
        p.box(x,965,15,15,col)
        p.text(x+30,981,desc,20,col,weight=700)
    p.text(1715,981,'右列均值覆盖全部输入，含未达短时目标的情况',20,soft,'end')
    p.foot('全窗要求逐核保留至少 90%，ISP 和 Display 均零丢行。短时目标另外检查 100 μs 低段比例是否不超过 10%。',
           '核 1 首次从计算切到流式访问的时点为 50 μs，核 3 同步时为 50 μs，异步时为 300 μs。两核此后每 500 μs 切换一次。')
    p.save('42V-独立输入下的低段与验收')

def alignment():
    lookup=indexed(load(OUT/'42V/一毫秒周期内的低段.csv'),'layout','mode','start_us')
    def take(m,i,k):return float(lookup['S',m,str(i*100)][k])
    tot=sum(take('c2',i,'low') for i in range(10))
    early=sum(take('c2',i,'low') for i in range(3))
    require(early==402 and tot==451)
    p=Sheet(1690,1110,'4.2V    /    同步切换    ·    每轮 1 ms 内的反馈和进度',
           'C2 的 451 个低段中，有 402 个出现在每轮前 300 μs',
           '把四个同步输入按程序的 1 ms 周期对齐。横轴每格含 4 次实跑各 40 轮的同一位置，共 160 段。每格宽 100 μs。')
    l=166;step=143;r=l+step*10
    x=lambda i:l+step*i
    def state(i,n,s,col,bg):
        p.box(x(i),211,n*step,46,bg)
        p.text(x(i+n*.5),242,s,20,col,'middle',700)
    p.text(55,242,'核 1、3',20,ink,weight=700)
    state(0,.5,'计算',soft,faint)
    state(.5,5,'两核同时流式读写     50 至 550 μs',rust,'#FCE9E4')
    state(5.5,4.5,'两核同时计算',soft,faint)
    modes=[('c2','C2 及两种 C3',blue),('c1','C1',teal),('fixed28','固定 28',gray)]
    p.text(55,318,'平均发出间隔（周期）',25,ink,weight=700)
    for j,(m,tag,hue) in enumerate(modes):
        left=[863,1165,1375][j]
        p.box(left,301,35,13,hue)
        p.text(left+49,317,tag,21,hue,weight=700)
    y=lambda v:561-(v-16)*7.65
    h=lambda v:919-v*1.57
    for j in [16,22,28,34,40]:
        p.line(l,y(j),r,y(j),grid);p.text(l-24,y(j)+8,j,19,soft,'end')
    for j in [0,40,80,120,160]:
        p.line(l,h(j),r,h(j),grid);p.text(l-24,h(j)+8,j,19,soft,'end')
    for j in (.5,5.5):
        p.line(x(j),347,x(j),561,rust,1.7,'6 7')
        p.line(x(j),662,x(j),919,rust,1.7,'6 7')
    for m,tag,hue in reversed(modes):
        points=[]
        for i in range(10):
            a=take(m,i,'mean_period')
            points.extend([(x(i),y(a)),(x(i+1),y(a))])
            if m=='c2':
                shifted=x(i+.5)+(34 if i in (0,5) else 0)
                p.text(shifted,y(a)+(-10 if i in (4,7) else 25),f'{a:.1f}',19,blue,'middle',700)
        p.poly(points,hue,4 if m!='fixed28' else 2)
    p.text(55,618,'低段数（每格共 160 段）',25,ink,weight=700)
    p.text(r,618,'上图间隔越大，NPU 越难获得新的发出机会',20,soft,'end')
    for i in range(10):
        for j,(m,_,hue) in enumerate(modes):
            v=int(take(m,i,'low'))
            cx=x(i+.5)+(j-1)*35
            p.box(cx-15,h(v),30,919-h(v),hue)
            if v:p.text(cx+(18 if j==1 and i==0 else 0),h(v)-8,v,18,hue,'middle',700)
    for i in range(11):
        p.line(x(i),919,x(i),929,soft)
        p.text(x(i),955,i*100,20,ink,'middle')
    p.text((l+r)/2,992,'距本轮起点的时间（μs）',20,ink,'middle')
    p.foot('C2 在第 100 至 200 μs 平均仍为 20.025 周期，160 段中有 153 段出现至少一核低于 90%。固定 28 同一位置为 14 段。',
           '两种 C3 的快速分支均未触发，和 C2 每段的间隔、等待分级、主导核与低核掩码都相同。对齐视图只描述这四次输入的重复模式。')
    p.save('42W-切换时刻与反馈滞后')

if __name__=='__main__':
    sampling()
    if (OUT/'42V/逐例指标.csv').exists():validation()
