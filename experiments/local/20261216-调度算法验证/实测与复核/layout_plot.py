"""Controlled measurements for 4.4B, with paired positions on the same scale."""
from graphics import *

def swap():
    data=indexed(load(OUT/'44B/地址与编号分解.csv'),'condition','t','cpu')
    p=Sheet(1580,1100,'4.4B    /    页表互换    ·    只对比单停',
        '两台 NPU 交换地址后，CPU 0 的受益方向',
        '数值为只停 NPU 0 减去只停 NPU 1 的 CPU 0 提交数，再除以同窗四核分母。单位为百分点。灰色区域按预设规则记为难分。')
    p.dot(65,200,7,blue)
    p.text(86,208,'交换前  n      NPU 0 用 P，NPU 1 用 Q',22,blue,weight=700)
    p.dot(590,200,7,purple,True)
    p.text(611,208,'交换后  s      NPU 0 用 Q，NPU 1 用 P',22,purple,weight=700)
    p.text(1519,208,'负值倾向停 1     /     正值倾向停 0',21,ink,'end')
    p.text(55,282,'CPU 0 页面',22,ink,weight=700)
    p.text(237,282,'NPU 布局',22,ink,weight=700)
    unit=32
    for j,center in enumerate([680,1248]):
        p.text(center,282,('1,500 μs    ·    核 1、3 计算','6,500 μs    ·    核 1、3 流式访存')[j],23,ink,'middle',700)
        p.box(center-unit,343,2*unit,600,faint)
        for k in range(-6,7,2):
            pos=center+unit*k
            p.text(pos,326,('+' if k>0 else '')+str(k),18,soft,'middle')
            p.line(pos,343,pos,943,gray if not k else grid,1.7 if not k else 1,'' if not k else '4 6')
    for i,grp in enumerate(['SR','SC','SD','HR','HC','HD']):
        y=392+i*100
        p.line(55,y-50,1520,y-50,gray if i==3 else grid,2 if i==3 else 1)
        c=teal if grp=='HD' else ink
        p.text(55,y+7,'均匀  S' if i<3 else '集中  H',22,c,weight=700 if grp=='HD' else 400)
        p.text(237,y+7,dict(R='R   同行',C='C   同存储体异行',D='D   不同存储体')[grp[1]],21,c,weight=700 if grp=='HD' else 400)
        for t,x0 in [('1500',680),('6500',1248)]:
            q=data[grp,t,'0']
            dx,dy=[float(q[k])*100 for k in ('Xn','Xs')]
            require(max(abs(dx),abs(dy))<=6)
            p.line(x0+unit*dx,y-16,x0+unit*dy,y+16,gray,2.4)
            for num,ty,color,outline in ((dx,y-16,blue,False),(dy,y+16,purple,True)):
                xpos=x0+unit*num
                left=num>=0
                p.dot(xpos,ty,6.8,color,outline)
                p.text(xpos+(14 if left else -14),ty+7,format(num,'+.3f'),20,color,'start' if left else 'end',700)
    p.line(55,943,1520,943)
    p.text(55,986,'HD 组两次均跨过 ±1 个百分点，CPU 0 更受益于暂停占用 P 的设备。其余布局的 CPU 0 在 1 个百分点容差下均未出现清晰反转。',21,teal,weight=700)
    p.foot('P 固定在存储体 0。H 把 CPU 0 的 1,024 页都放在存储体 0。S 将其均分到八个存储体。R 指同编号页位于同一行的前后两半。',
           '每点为一次 110 μs 暂停去掉前 10 μs 后的配对结果。不同核、相邻窗口共享系统状态。该图只解释这两个时点，未计长期限速代价。')
    p.save('44B-CPU0地址交换')

def waits():
    q=indexed(load(OUT/'44B/指针核实际提交与内存排队.csv'),'layout','t','cpu','arm')
    p=Sheet(1550,1055,'4.4B    /    存储体集中访问    ·    CPU 0',
        'CPU 0 的排队时间与异行冲突率可以反向变化',
        '6,500 μs 开始单停。比较 6,510 到 6,610 μs 内的指令提交与数据读。P 和 CPU 0 共用存储体 0，Q 位于存储体 1。')
    for x,txt in [(55,'发出方式'),(390,'提交指令数'),(755,'平均等待调度'),(1150,'每千笔读的异行冲突')]:
        p.text(x,225,txt,23,ink,weight=700)
    for x,dx,label in [(390,290,'0–2,000 条'),(755,290,'0–50 ns'),(1150,300,'0–1,000 次')]:
        p.text(x,266,label,19,soft)
    p.line(55,290,1495,290)
    for i,layout in enumerate(('HDn','HDs')):
        y=341+285*i
        p.text(55,y,layout+('    ·    NPU 0 使用 P' if i==0 else '    ·    NPU 1 使用 P'),24,ink,weight=700)
        for j,arm in enumerate(('a','b0','b1')):
            h=y+58+61*j
            r=q[layout,'6500','0',arm]
            same=(i==0 and arm=='b0') or (i==1 and arm=='b1')
            label='正常发出' if arm=='a' else '仅停 NPU '+arm[1]+('   (P)' if same else '   (Q)')
            color=gray if arm=='a' else teal if same else blue
            p.text(55,h+7,label,22,color,weight=700 if same else 400)
            for x,w,key,scale,label in [
                (390,216,'submitted',2000,format(int(r['submitted']),',')),
                (755,230,'queue_ns',50,format(float(r['queue_ns']),'.2f')+' ns'),
                (1150,218,'conflicts_per_1k',1000,format(float(r['conflicts_per_1k']),'.1f'))]:
                dx=w*float(r[key])/scale
                require(0<=dx<=w)
                p.box(x,h-11,dx,22,color)
                p.text(x+dx+13,h+7,label,21,color,weight=700)
        p.line(55,y+221,1495,y+221)
    p.text(55,905,'与正常发出相比，在两个放置方向中暂停使用 P 的设备，CPU 0 的提交都增加了，读排队更短，异行冲突比例却更高。',22,teal,weight=700)
    p.foot('分母为 CPU 0 在控制器获安排的读突发。等待调度取入队至被选中的时间，未包含后续命令和数据返回。读突发与提交指令不一一对应。',
           '这是实际工作量、存储体压力、队列和 CPU 进度共同变化的记录。不能把冲突率或某项等待时间单独解释成全部原因。')
    p.save('44B-排队与异行冲突')
if __name__=='__main__':
    swap()
    waits()
