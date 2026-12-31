"""Graph all 680 measured progress samples, paired by phase and control."""
from figures import *
from collections import defaultdict
from stage3_check import C1,C2


def step(size):
    return next(x for x in (100,200,250,500,1000,2000,2500,5000,10000,15000,20000,25000,40000) if 4*x>=size)


def lines():
    groups=defaultdict(list)
    for r in read('s4b_cumulative.csv'):
        if r['window']!='full68':continue
        k=(r['phase'],r['kind'],r['series'])
        a=groups[k]
        assert len(a)+1==int(r['absolute_slice'])
        a.append(int(r['delta']))
    assert len(groups)==8 and all(len(a)==680 for a in groups.values())
    v=Graph('04B-长窗累计差值','连续运行 68 ms 时，排名随时间的变化',
            '从同一次执行的计量起点累计，每 100 μs 采样。正值表示减号左方多完成分块。竖线处复核前 34 ms，执行未中断。',h=1170)
    labels={R:'RT',G:'G',C1:'C1',C2:'C2'}
    colors={R:BLUE,G:TEAL,C1:BLUE,C2:TEAL}
    for i,kind in enumerate(('G_minus_RT','C2_minus_C1')):
        opts=(C1,C2) if i==0 else (R,G)
        vals=[0]+[n for ph,op in product(PHASES,opts) for n in groups[ph,kind,op]]
        tick=step(max(vals)-min(vals))
        miny=floor(min(vals)/tick)*tick
        maxy=ceil(max(vals)/tick)*tick
        if miny==maxy:maxy+=tick
        top=261+i*441
        head=['同一种反馈，比较仲裁　G − RT','同一种仲裁，比较反馈　C2 − C1'][i]
        v.txt(67,top-68,head+'  （块）',26,weight=700)
        for index,op in enumerate(opts):
            x0=1040+index*242
            v.line(x0,top-78,x0+42,top-78,colors[op],4,'stroke-dasharray="12 5"' if index else '')
            label=({'confirm1':'单段反馈 C1','confirm2':'双段反馈 C2','rt':'视频优先 RT','guard1024':'联合检查 G'})[op]
            v.txt(x0+57,top-71,label,21,colors[op],weight=600)
        for j,ph in enumerate(PHASES):
            xleft=157+744*j
            y=lambda u:top+228*(maxy-u)/(maxy-miny)
            x=lambda z:xleft+575*z/680
            v.txt(xleft,top-15,ZH[ph],22,weight=600)
            for a in range(miny,maxy+1,tick):
                v.txt(xleft-12,y(a)+7,f'{a:,}'.replace('-','−'),18,DIM,'end')
                v.line(xleft,y(a),x(680),y(a),'#7894A2' if a==0 else GRID,2.1 if a==0 else 1)
            for n in (0,170,340,510,680):
                v.line(x(n),y(maxy),x(n),y(miny),GOLD if n==340 else GRID,1.9 if n==340 else 1.0)
                v.txt(x(n),top+254,str(n//10)+(' ms' if n==680 else ''),18,GOLD if n==340 else DIM,'middle')
            for t,op in enumerate(opts):
                vals=groups[ph,kind,op]
                v.path([(x(n),y(u)) for n,u in enumerate([0]+vals)],colors[op],3,'stroke-dasharray="12 4"' if t else '')
                for n in (340,680):v.dot(x(n),y(vals[n-1]),colors[op],5.2)
                tx=xleft+t*297
                fmt=lambda val:f'{val:+,}'.replace('-','−')
                v.txt(tx,top+299,f'{labels[op]}   {fmt(vals[339])}  →  {fmt(vals[-1])}',21,colors[op],weight=600)
    v.finish('数字标出 34 ms 与 68 ms 两个时刻的累计差值。后 34 ms 的区间差等于二者之差。上下两排纵轴刻度不同。')

if __name__=='__main__':lines()
