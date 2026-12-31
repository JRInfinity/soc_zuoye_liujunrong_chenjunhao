"""See the shifted timing of an exactly conserved DMA budget and CPU slow intervals."""
from auditlib import read,keyed
from figures import Graph,INK,DIM,GRID,SOFT,BLUE,GOLD,TEAL,BAD


def plot():
    detail=read('s3b_sample_timeline.csv')
    summary=keyed('s3b_sample_summary.csv',('control',))
    modes=('self','shuffle','strict')
    names=('原序','等机会重排','保留相邻次数')
    colors=(BLUE,GOLD,TEAL)
    g=Graph('03B-同机会的时间分布','发出机会总数相同，出现的时刻不同',
            '90 Hz，种子 3，G 仲裁。三次回放都提供 1,039,385 个机会。按严格重排后间隔变化的段数选取本例。',w=1660,h=1100)
    x=lambda j:255+3.1*j
    y=lambda v:314-v/210
    g.txt(68,185,'相对原序累计多出的发出机会（次）',23,INK,weight=600)
    for p in (15000,0,-15000,-30000):
        g.line(x(0),y(p),x(340),y(p),DIM if p==0 else GRID,2 if p==0 else 1.2)
        g.txt(227,y(p)+6,f'{p:,}',19,DIM,'end')
    for mark in (0,50,100,150,200,250,300,340):
        g.line(x(mark),y(18000),x(mark),y(-35000),GRID,1.1)
        g.txt(x(mark),513,mark//10,20,DIM,'middle')
        g.txt(x(mark),989,mark//10,20,DIM,'middle')
    g.txt(1350,512,'时间（ms）',20,DIM)
    g.txt(1350,988,'时间（ms）',20,DIM)
    g.txt(68,584,'各核 IPC 保留率低于 90% 的时段，每条竖线代表 100 μs',23,INK,weight=600)
    g.txt(1443,584,'低段数',21,DIM,'end')
    g.txt(1592,584,'总块数',21,DIM,'end')
    for i,(k,label,col) in enumerate(zip(modes,names,colors,strict=True)):
        row=summary[k]
        assert int(row['final_slots'])==1039385
        lines=[t for t in detail if t['control']==k]
        assert [int(q['segment']) for q in lines]==list(range(1,341))
        values=[0]+[int(q['slot_delta_to_self']) for q in lines]
        assert min(values)>-35000 and max(values)<18000 and values[-1]==0
        sty='stroke-dasharray="10 5"' if i==2 else ''
        g.path([(x(j),y(v)) for j,v in enumerate(values)],col,2.9,sty)
        g.line(1342,258+i*63,1392,258+i*63,col,3.6,sty)
        g.txt(1409,265+i*63,label,21,INK,weight=600)
        z=635+116*i
        g.txt(66,z+36,label,21,INK,weight=600)
        for cpu in range(4):
            a=z+20*cpu
            g.txt(233,a+5,'核 '+str(cpu),16,DIM,'end')
            g.rect(x(0),a-6,x(340)-x(0),13,SOFT)
            for j,q in enumerate(lines):
                if int(q['low_cpu'+str(cpu)]):g.rect(x(j),a-6,3.1,13,col)
        g.txt(1443,z+36,row['low_slices'],24,INK,'end',600)
        g.txt(1592,z+36,format(int(row['tiles']),','),24,INK,'end',600)
    j=next(i for i,q in enumerate([0]+[int(q['slot_delta_to_self']) for q in detail if q['control']=='shuffle']) if q==-32292)
    g.dot(x(j),y(-32292),GOLD,5)
    g.txt(1342,462,'最大落后 32,292 次',20,GOLD)
    g.line(69,545,1592,545)
    g.finish('一段里任意核低于 90%，低段数加一。两种重排保留每种间隔与段机会数的组合次数，严格重排还保留各相邻间隔组合的次数。')


if __name__=='__main__':plot()
