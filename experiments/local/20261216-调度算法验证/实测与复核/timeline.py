"""Trace a real counterexample using the measured 100 us aggregates."""
from graphics import *
from phase42 import counterexample
from dynamics import signal

def study41():
    d=counterexample()
    sets={'all':d,'compute':d[::2],'stream':d[1::2],'p20_tail':d[171:]}
    out=[]
    for key,z in sets.items():
        for kind,pred in [('all',lambda r:True),('over1.12',lambda r:r['over']),
                          ('overT',lambda r:r['above_T']),('over1.12_n_le4',lambda r:r['over'] and r['miss']<=4)]:
            active=[r for r in z if pred(r)]
            out.append(dict(subset=key,reason=kind,n=len(active),
                    any_low=sum(r['low'] for r in active),dominant_low=sum(r['is_cpu_low'] for r in active),
                    min_n=min((r['miss'] for r in active),default=''),
                    max_n=max((r['miss'] for r in active),default=''),
                    **{f'low{i}':sum(r[f'ratio{i}']<.9 for r in active) for i in range(4)},
                    **{f'leader{i}':sum(r['cpu']==i for r in active) for i in range(4)}))
    emit('41/反例同段信号与进度.csv',out)
    require(all(z['p']==20 for z in d[171:]) and sum(z['low'] for z in d[171:])==180)
    require(sum(r['above_T'] for r in d)==30 and max(r['miss'] for r in d if r['above_T'])==4)
    require(sum(r['over'] and r['is_cpu_low'] for r in d)==5)
    require(all(r['miss']<=4 for r in d[::2] if r['over']))
    require(d[150]['miss']==2 and d[150]['cpu']==3 and d[150]['mask']=='5')
    return d

def figure(d):
    p=Sheet(1660,1420,'4.1    /    同一条实测轨迹     ·     C2 双段确认     ·     100 μs 交替',
        '等待最高的核与真正掉速的核可能不同',
        '上图每格 100 μs。红色表示本段 CPU 提交数不足对应四核 CPU-only 的 90%。控制器只读取缺失等待，看不到红色标记。')
    x0=253;dx=3.3;end=x0+400*dx
    x=lambda i:x0+dx*i
    c=ink
    p.text(55,229,'DMA 间隔',22,c,weight=700)
    p.text(55,261,'1 GHz 时钟周期',18,soft)
    for n in (16,20,24,28,32):
        y=320-7*(n-16)
        p.text(x0-20,y+5,n,17,soft,'end')
        p.line(x0,y,end,y)
    p.poly([(x(i+j),320-(r['p']-16)*7) for i,r in enumerate(d) for j in (0,1)],blue,3)
    p.text(981,245,'从 17.1 ms 至窗口结束，一直维持 20 周期',22,blue,weight=700)
    p.line(x(171),252,x(171),321,blue,1.2,'5 4')
    for i in range(4):
        y=355+i*47
        p.text(55,y+23,'CPU '+str(i),20,ink,weight=700)
        total=sum(r['ratio'+str(i)]<.90 for r in d)
        p.text(224,y+23,f'{total} 段',19,rust if i in (0,2) else soft,'end')
        p.box(x0,y,end-x0,31,faint)
        for j,r in enumerate(d):
            if r['ratio'+str(i)]<.9:p.box(x(j),y,dx,31,rust)
    p.text(55,603,'NPU 完成量',22,ink,weight=700)
    p.text(55,635,'两台合计，块 / 段',18,soft)
    for v in (0,120,240):
        yy=697-v*.53
        p.text(232,yy+6,v,17,soft,'end')
        p.line(x0,yy,end,yy)
    for i,r in enumerate(d):
        yy=r['tiles']*.53
        p.box(x(i),697-yy,dx,yy,teal)
    for i in range(0,401,50):
        p.text(x(i),733,str(i//10),20,soft,'middle')
        p.line(x(i),699,x(i),708,soft)
    p.text(1627,733,'ms',19,soft,'end')
    for i in (144,160):p.line(x(i),193,x(i),700,purple,2,'7 5')
    p.line(x(144),182,x(160),182,purple,3)
    p.text(x(144)-10,189,'放大区间',18,purple,'end')
    p.line(55,769,1605,769)
    p.text(55,818,'放大 14.4–16.0 ms',28,ink,weight=700)
    p.text(465,817,'第 151 段只有 CPU 3 的 2 次缺失贡献了最大等待比。该核仍保留了 99.99% 的进度。',21,soft)
    cols=d[144:160]
    x_start=244; ww=84
    fields=['段号','核 1、3 的状态','最大等待比','主导核 / 缺失次数','CPU 0 保留率','CPU 1 保留率','CPU 2 保留率','CPU 3 保留率','本段间隔（周期）','NPU 完成块']
    for i,f in enumerate(fields):
        y=869+42*i
        p.text(55,y,f,20,ink,weight=700 if i in (2,3,4,6) else 400)
        for j,r in enumerate(cols):
            col=x_start+j*ww
            mark=r['idx']==151
            cell=[str(r['idx']),'算' if r['state']=='compute' else '访存',
                  f"{r['wait_ratio']:.3f}",f"{r['cpu']} / {r['miss']}",
                  *(f"{100*r['ratio'+str(k)]:.1f}%" for k in range(4)),str(r['p']),str(r['tiles'])][i]
            low=4<=i<=7 and r['ratio'+str(i-4)]<.90
            bg='#F9E1DD' if low else '#EAE7FA' if mark else faint if i%2==0 else white
            fg=rust if low else purple if mark else ochre if i==2 and r['over'] else ink
            p.box(col,y-26,ww-2,39,bg)
            p.text(col+(ww-2)/2,y,cell,18,fg,'middle',700 if mark or low else 400)
    p.foot('上图紫色虚线给出下表范围。每列 100 μs，CPU 保留率显示至一位小数，判定使用未取整的指令数。主导核后的数字是该核缺失样本数。',
           '第 151 段对应选参值 5.349676，严格大于才进入 C3 的严重分支。图中控制器是 C2，全窗共 148 次超过 1.12，其中主导核也低于 90% 的只有 5 次。')
    p.save('41B-等待信号与真实进度')
if __name__=='__main__':figure(study41())
