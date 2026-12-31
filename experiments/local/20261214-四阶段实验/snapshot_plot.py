"""Two views of measured memory traffic, joined even though origins and banks are not cross-tabulated."""
from auditlib import keyed,read
from figures import Graph,INK,DIM,BLUE,TEAL,GOLD,SOFT,GRID


def plot():
    time=keyed('s2_timeline.csv',('phase','policy','slice'))['original','rt','1']
    devices=keyed('dram_first_by_requestor.csv',('owner','direction'))
    raw=read('dram_first_by_bank.csv')
    paired=keyed('dram_first_total.csv',('direction',))
    n=sum(int(c['scheduled_bursts']) for c in paired.values())
    accepted=sum(int(c['controller_accepted']) for c in paired.values())
    banks=[tuple(int(q[k]) for k in ('bank_index','read_bursts','write_bursts')) for q in raw]
    assert len(banks)==16 and sum(r+w for _,r,w in banks)==n
    sources=[('cpu0.data','CPU 0  追逐'),('cpu1.data','CPU 1  流式'),('cpu2.data','CPU 2  追逐'),('cpu3.data','CPU 3  流式'),
             ('writebacks','缓存写回'),('npu0','NPU 0'),('npu1','NPU 1'),('stream0','ISP'),('stream1','Display')]
    def get(tag,d):
        return int(devices.get((tag,d),{}).get('full_burst_equivalent',0))
    flows=[(title,get(key,'Read'),get(key,'Write')) for key,title in sources]
    assert sum(rd+wr for _,rd,wr in flows)==n
    amount=int(time['slots'])
    g=Graph('02E-同一百微秒的请求者与存储体',f'{amount:,} 次 DMA 发出机会，DRAM 同期安排了 {n:,} 笔突发',
            '75 Hz 原相位，视频优先，单段确认，计量窗第 1 段。CPU 经过缓存进入内存控制器，设备共用的 DMA 门控不限制 CPU 发出请求。',
            w=1760,h=1040)
    g.txt(68,205,'按请求来源',30,INK,weight=600)
    g.txt(956,205,'按 DRAM 存储体编号',30,INK,weight=600)
    g.rect(1442,182,31,20,BLUE)
    g.txt(1484,201,'读突发',21)
    g.rect(1571,182,31,20,TEAL)
    g.txt(1614,201,'写突发',21)
    x0=271
    w=396
    g.txt(67,266,'来源',20,DIM)
    g.txt(x0,266,'总量按每笔 64 B 换算',20,DIM)
    g.txt(760,266,'读',21,BLUE,'end',600)
    g.txt(866,266,'写',21,TEAL,'end',600)
    g.line(64,282,879,282)
    for i,(name,rd,wr) in enumerate(flows):
        assert rd+wr<=2000
        y=316+54*i
        if i in (4,5,7):g.line(64,y-27,879,y-27)
        g.txt(68,y+7,name,22)
        a,b=w*rd/2000,w*wr/2000
        g.rect(x0,y-11,a,22,BLUE)
        g.rect(x0+a,y-11,b,22,TEAL)
        g.txt(760,y+7,f'{rd:,}',22,INK,'end')
        g.txt(866,y+7,f'{wr:,}',22,INK,'end')
    g.line(64,777,879,777)
    g.txt(68,816,'合计',23,INK,weight=600)
    g.txt(760,816,format(sum(k for _,k,_ in flows),','),23,INK,'end',600)
    g.txt(866,816,format(sum(k for _,_,k in flows),','),23,INK,'end',600)
    g.txt(956,266,'每个编号的读写突发数',20,DIM)
    y0=750
    x1=1030
    width=656
    h=443
    for t in range(0,1001,250):
        y=y0-h*t/1100
        g.line(x1,y,x1+width,y)
        g.txt(x1-13,y+7,format(t,','),19,DIM,'end')
    for i,rd,wr in banks:
        assert rd+wr<=1100
        x=x1+(i+.5)*width/16
        bar=28
        a,b=h*rd/1100,h*wr/1100
        g.rect(x-bar/2,y0-a,bar,a,BLUE)
        g.rect(x-bar/2,y0-a-b,bar,b,TEAL)
        g.txt(x,783,i,20,DIM,'middle')
        if i in (0,9,13):
            g.txt(x,y0-a-b-13,format(rd+wr,','),19,INK,'middle',600)
    high=max(banks,key=lambda q:q[1]+q[2])
    low=min(banks,key=lambda q:q[1]+q[2])
    g.txt(1685,827,f'编号 {high[0]} 的总量是编号 {low[0]} 的 {(high[1]+high[2])/(low[1]+low[2]):.2f} 倍',21,DIM,'end')
    g.rect(64,865,1632,65,SOFT)
    g.txt(84,907,f'同段控制器入口新受理 {accepted:,} 笔。DRAM 安排的写突发比当段新受理的写多 {n-accepted} 笔，窗口开始和结束时都可能有排队的请求。',24,INK)
    g.finish('这两种分法的读写合计分别相等。缓存写回共享 writebacks 标签，无法逐核拆开。未记录每个来源到每个存储体的交叉分布。')


if __name__=='__main__':plot()
