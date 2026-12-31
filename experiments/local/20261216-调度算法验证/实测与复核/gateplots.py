"""Figures use the independently derived timing and control records."""
from graphics import *

def ledger():
    samples=load(OUT/'42M/反馈最大核变化.csv')
    sel=[z for z in samples if z['original_level']=='S' and z['usable']=='1']
    require(len(sel)==43 and all(z['matched_level']!='S' for z in sel))
    sel.sort(key=lambda r:float(r['original']))
    ex=next(q for q in load(OUT/'42M/逐核计数配对.csv') if (q['phase'],q['idx'],q['cpu'])==('100','151','3'))
    v=next(q for q in samples if q['phase']=='100' and q['idx']=='151')
    ref=float(load(OUT/'41/C3阈值.csv')[0]['threshold'])
    require(float(ex['original'])==ref and v['original_level']=='U')
    p=Sheet(1650,1000,'4.2M    /    用相同的等待记录更换统计分母',
            '原先的 43 次严重超限，按实际入账目标计数后全部消失',
            '每条竖线连接同一段内的两个四核最大等待比。只取原来严格超过阈值的可作用段，按原比值从小到大排列。')
    y=lambda n:626-29*n
    for n in (0,2,4,6,8,10,12,14):
        p.line(128,y(n),1560,y(n))
        p.text(104,y(n)+7,str(n),19,soft,'end')
    p.text(55,189,'倍',20,soft)
    p.line(125,y(ref),1558,y(ref),ochre,2,'7 6')
    for i,r in enumerate(sel):
        x=151+33*i
        a,b=map(lambda f:float(r[f]),('original','matched'))
        p.line(x,y(a),x,y(b),grid,3)
        p.dot(x,y(a),5.4,rust)
        p.dot(x,y(b),5.4,teal)
        if i in (0,9,19,29,39,42):p.text(x,658,i+1,19,soft,'middle')
    p.box(129,y(ref)+5,183,31,white)
    p.text(139,y(ref)+28,f'严重阈值 {ref:.3f}',20,ochre,weight=700)
    for x,hue,s in [(199,rust,'原统计，等待累计除以新缺失数'),(744,teal,'匹配统计，等待累计除以入账目标数')]:
        p.dot(x,187,6,hue)
        p.text(x+20,195,s,20,hue,weight=700)
    p.text(55,728,'另一条临界样本',24,ink,weight=700)
    p.text(285,728,'100 μs 切换的原 C2，第 151 段 CPU 3 当时恰等于严重阈值，不在上面 43 段中。',21,soft)
    n,d=int(ex['targets']),int(ex['cross'])
    for i in range(n):
        p.box(56+i*57,765,49,46,blue if i<d else teal)
    p.text(56,845,f'较早到达 {d} 个，贡献 {int(ex["cross_wait"])/1000:,.0f} ns',21,blue,weight=700)
    p.text(56,881,f'其余 {n-d} 个，贡献 {(int(ex["wait"])-int(ex["cross_wait"]))/1000:,.0f} ns',21,teal,weight=700)
    p.text(712,789,'同一个 1,684 ns 累计值',21,soft)
    for x,t,hue,k in [(710,'按 2 次新缺失',rust,'original'),(1125,'按 10 个入账目标',teal,'matched')]:
        p.text(x,838,t,20,hue,weight=700)
        p.text(x,882,f'{1684/(2 if k=="original" else 10):g} ns    /    {float(ex[k]):.3f} 倍',27,ink,weight=700)
    p.foot('以每核单独校准的平均等待归一化。临界段换分母后，四核最大值变为 CPU 2 的 1.077 倍。轨迹复算与九次新闭环分开评价。')
    p.save('42M-原生与匹配目标计数')

def tails():
    rows=load(OUT/'43A/暂停和残留.csv')
    dual=sorted((r for r in rows if r['mode']=='both'),key=lambda z:(int(z['t']),int(z['device'])))
    require(len(dual)==20 and not any(int(r['censored']) for r in dual))
    last=max(dual,key=lambda z:int(z['residual_ps']))
    require(int(last['t'])==3500 and last['device']=='0' and int(last['residual_ps'])==8916500 and int(last['device_ps'])==8000)
    p=Sheet(1670,1070,'4.3A    /    双 NPU 停止发出新请求后的排空过程',
            '最慢的一次，设备端 8 ns 清空，DRAM 写数据到 8.9165 μs 才结束',
            '每个时间点同时暂停两台 NPU，读写仍可自然结束。每行的上条为 NPU 0，下条为 NPU 1。横轴从掩码生效开始。')
    left=274
    xx=lambda u:left+111*u
    p.text(55,223,'暂停时刻',21,soft,weight=700)
    for x,col,label0 in [(388,blue,'NPU 0 最后残留'),(686,teal,'NPU 1 最后残留'),(991,rust,'设备端最后接收或应答')]:
        p.box(x,207,20,16,col);p.text(x+31,223,label0,20,col,weight=700)
    p.text(1596,223,'结束 / μs',20,soft,'end')
    for j in range(11):
        p.line(xx(j),246,xx(j),830,ochre if j==10 else grid,2 if j==10 else 1.3,'6 5' if j==10 else '')
        p.text(xx(j),867,j,20,ochre if j==10 else soft,'middle')
    for i,r in enumerate(dual):
        k=i//2;d=i%2
        yy=269+k*57+d*20
        if not d:
            p.text(55,yy+18,f"{int(r['t']):,} μs",21,ink,weight=700)
            p.text(218,yy+18,'计算' if k<5 else '流式',18,soft,'middle')
        v=int(r['residual_ps'])/1e6
        hue=blue if d==0 else teal
        p.box(left,yy-6,xx(v)-left,12,hue)
        p.line(xx(int(r['device_ps'])/1e6),yy-8,xx(int(r['device_ps'])/1e6),yy+8,rust,3.6)
        p.text(1596,yy+7,f'{v:.4f}',19,hue,'end',700)
    p.line(55,535,1630,535,grid)
    p.text(xx(5),920,'距暂停的时间（μs）',22,ink,'middle',700)
    p.text(xx(10)+15,919,'候选过渡期 10 μs',21,ochre,'end',700)
    p.foot('在 20 个暂停源窗口中，19 个最后消失的是写数据尾。最慢一次暂停时，NPU 0 尚有 21 笔写等待内存控制器调度。',
           '过渡期按最大值上取整到微秒后加 1 μs，最短 2 μs。适用范围是当前开发工况。后续每次探测都要检查过渡期结束时是否仍有残留。')
    p.save('43A-设备在途与写数据尾')

if __name__=='__main__':
    ledger()
    tails()
