"""Paired 4.4C experiments. Rebuild the figures from the independently calculated evidence."""
from graphics import *
from directed import FIXED,INPUTS,DYNAMIC
BOX=OUT/'44C'

def reversals():
    effects=indexed(load(BOX/'长窗地址与编号分解.csv'),'n','cpu')
    d=indexed(load(BOX/'逐例指标.csv'),'condition','mode')
    p=Sheet(1660,1150,'4.4C    /    单台限速    ·    40 ms    ·    每个点均配对四核分母',
         '交换 NPU 的物理页后，CPU 0 的限速偏好在集中组反转',
         '横轴为只限 NPU 0 减去只限 NPU 1 的全窗进度差，单位为百分点。正值偏向限 0，负值偏向限 1。灰色区间为 ±1 个百分点。')
    p.dot(65,199,7,blue)
    p.text(86,207,'交换前  n     NPU 0 使用 P',22,blue,weight=700)
    p.dot(522,199,7,purple,True)
    p.text(544,207,'交换后  s     NPU 1 使用 P',22,purple,weight=700)
    p.text(1602,207,'每次仅挡一台，另一台不能补用',21,soft,'end')
    extent=max(abs(float(q[k]))*100 for q in effects.values() for k in ('Xn','Xs'))
    high=max(3,math.ceil(extent))
    inc=1 if high<=4 else 2
    if inc>1:high+=high%2
    scale=198/high
    heads=['CPU 0','CPU 2','四核中最低进度']
    cx=[493,938,1383]
    for x,title in zip(cx,heads):
        p.text(x,270,title,24,ink,'middle',700)
        p.box(x-scale,324,2*scale,656,faint)
        for j in range(-high,high+1,inc):
            t=x+j*scale
            p.text(t,309,format(j,'+d') if j else '0',18,soft,'middle')
            p.line(t,325,t,979,gray if j==0 else grid,1.7 if not j else 1,'' if j==0 else '4 6')
    p.text(55,271,'CPU 0 页面',22,ink,weight=700)
    p.text(168,309,'种子  /  视频',18,soft)
    for i,(layout,s,hz) in enumerate(it.product(('SD','HD'),'ef',(75,90))):
        left=f'{s}{hz}{layout}n';right=left[:-1]+'s'
        y=365+82*i
        p.line(55,y-41,1601,y-41,gray if i==4 else grid,2 if i==4 else 1.2)
        c=blue if i<4 else teal
        if i%4==0:p.text(55,y+8,'均匀' if i<4 else '集中',23,c,weight=700)
        p.text(168,y+7,f'{s}   {hz} Hz',20,ink)
        for j,x in enumerate(cx):
            if j<2:
                raw=effects[left,str(j*2)]
                a,b=[float(raw[f])*100 for f in ('Xn','Xs')]
            else:
                a,b=[100*(float(d[k,'one0']['rmin'])-float(d[k,'one1']['rmin'])) for k in (left,right)]
            require(max(abs(a),abs(b))<=high)
            p.poly([(x+scale*a,y-15),(x+scale*a,y),(x+scale*b,y),(x+scale*b,y+15)],gray,1.8)
            for val,ty,col,hollow in ((a,y-15,blue,False),(b,y+15,purple,True)):
                point=x+val*scale
                p.dot(point,ty,6.5,col,hollow)
                offset=1 if val<0 else -1
                p.text(point+offset*14,ty+7,format(val,'+.3f'),19,col,'start' if offset==1 else 'end',700)
    p.line(55,980,1601,980)
    p.text(55,1028,'P 位于存储体 0，Q 位于存储体 1。CPU 0 集中组只访问存储体 0。最右列分别先取全窗最慢核，再做两次运行的差。',21,ink)
    p.foot('受控布局中每颗核的方向，用两次真实的单台限速和它们共同的分母计算。淡灰区外的两点落在零线两侧，才定义为清晰反转。',
           '每次限制时长及公共间隔相同，实际获准请求与内存服务可能不同。这里只比较方向，完整验收还包括逐核进度、两路视频和短时保护。')
    p.save('44C-限速方向和地址互换')

def vote_counts():
    q=indexed(load(BOX/'逐例指标.csv'),'condition','mode')
    p=Sheet(1640,1410,'4.4C    /    40 ms 内的实际选择    ·    20 个输入    ·    两种在线机制',
      '集中访问时，按存储体判断的策略持续选中与 CPU 0 同一存储体的 NPU',
      '每条横带汇总同一个输入中的 40 次控制。颜色顺序对应右侧四列。只有投票方向一致且至少有一票才定向限速。')
    pal=(blue,purple,'#B6C7D1','#E5EBEE')
    for i,s in enumerate(('限制 NPU 0','限制 NPU 1','退回轮换','首轮无历史')):
        p.box(55+245*i,181,29,18,pal[i])
        p.text(95+245*i,198,s,20,ink)
    p.text(1580,198,'按 1 ms 周期计数',20,soft,'end')
    p.text(55,265,'地址',21,ink,weight=700);p.text(173,265,'输入',21,ink,weight=700)
    for x,method in ((320,'存储体重叠  bank'),(976,'两次暂停  active')):
        p.text(x,265,method,23,ink,weight=700)
        for i,title in enumerate(('限 0','限 1','轮换','起步')):
            p.text(x+420+i*57,265,title,19,soft,'middle')
    y0=320
    step=48
    for j,(layout,short) in enumerate(zip(('O','SDn','SDs','HDn','HDs'),('原始','均匀 n','均匀 s','集中 n','集中 s'))):
        for i,(s,h) in enumerate(it.product('ef',(75,90))):
            y=y0+step*(j*4+i)
            cid=s+str(h)+layout
            if i==0:
                p.line(55,y-25,1582,y-25,gray if j==3 else grid,1.5)
                p.text(55,y+7,short,21,teal if j>2 else ink,weight=700)
            p.text(173,y+7,s+'   '+str(h)+' Hz',20,soft)
            for x,m in zip((320,976),DYNAMIC):
                v=q[cid,m]
                values=[int(v[f]) for f in ('k0','k1','ka')]+[int(m=='bank')]
                require(sum(values)==40)
                pos=x
                for k,n in enumerate(values):
                    if n:p.box(pos,y-11,n*9.2,22,pal[k])
                    pos+=n*9.2
                    p.text(x+420+57*k,y+7,str(n),20,pal[k] if k<2 and n else ink if n else gray,'middle',700 if n else 400)
    p.line(55,1256,1582,1256)
    p.text(55,1297,'n 表示 NPU 0 使用 P，s 表示 NPU 1 使用 P。同一类布局的 n 与 s 只交换两台 NPU 的页。原始布局没有指定 P。',21,soft)
    p.foot('bank 在第一个周期缺少历史，先轮换。active 每周期的前 240 μs 包含两次单台探测，图中选择只决定剩下的 760 μs。',
           '灰蓝色的轮换包括变化微弱、样本不足、相反投票。横带按类别汇总次数，实际选择顺序可查时序记录。')
    p.save('44C-两种策略的选择和弃权')

def pass_rates():
    q=indexed(load(BOX/'三种地址下的分配和验收.csv'),'series','mode')
    p=Sheet(1640,1140,'4.4C    /    四核 CPU    ·    两台 NPU    ·    ISP 与 Display',
         '同一种发出策略在三种地址条件下的达标范围',
         '逐核保留率均 ≥90% 且视频零丢行为全窗达标。再要求 400 段中低段不超过 40 才计入双达标。横条按各组输入数量归一。')
    p.box(55,183,28,18,teal);p.text(99,200,'双达标',21,ink)
    p.box(260,183,28,18,'#DCA968');p.text(304,200,'只过全窗',21,ink)
    p.box(502,183,28,18,faint);p.text(547,200,'全窗未通过',21,ink)
    p.text(1580,200,'完成量为所有输入的平均值，包含未达标结果',20,soft,'end')
    columns=[('O','原始地址',4),('SD','均匀访问',8),('HD','集中访问',8)]
    px=(314,754,1194)
    for (series,label0,n),x in zip(columns,px):
        p.text(x,265,f'{label0}  ·  {n} 个输入',24,ink,weight=700)
        for dx,word in [(0,'比例'),(210,'全窗'),(280,'双达标'),(380,'完成块')]:
            p.text(x+dx,305,word,18,soft,'end' if dx else 'start')
    p.text(55,305,'策略或对照',21,ink,weight=700)
    choices=list(zip(FIXED,['固定 '+str(u)+' 周期' for u in (24,28,32,36,40)]))+[
       ('one0','只限 NPU 0'),('one1','只限 NPU 1'),('alt','轮换'),('both','同时限制'),
       ('bank','按存储体重叠'),('active','先探测再选择'),('probe','只探测  *'),('neutral','探测后轮换  *')]
    for i,(m,title) in enumerate(choices):
        y=353+i*51+sum(i>=j for j in (5,9,11))*13
        if i in (0,5,9,11):p.line(55,y-30,1584,y-30)
        p.text(55,y+7,title,21,blue if m in DYNAMIC else soft if i>=11 else ink,
            weight=700 if m in DYNAMIC else 400)
        for (s,_,n),x in zip(columns,px):
            z=q[s,m]
            require(int(z['n'])==n)
            a,b=[int(z[k]) for k in ('pass_main','pass_short')]
            t=int(z['both_tiles'])/n
            for j,c in enumerate([teal]*b+['#DCA968']*(a-b)+[faint]*(n-a)):
                p.box(x+154*j/n,y-11,154/n-2,22,c)
            p.text(x+210,y+7,f'{a}/{n}',20,ink,'end')
            p.text(x+280,y+7,f'{b}/{n}',20,teal if b==n else ink,'end',700)
            p.text(x+380,y+7,format(t,',.0f'),20,soft,'end')
    p.foot('带 * 的两项用于分解探测开销。每个输入的完成块取两台 NPU 的合计。表中仅为相同条件集的描述，达标覆盖不同的行不能直接算性能收益。',
           '均匀和集中各含交换前、交换后两种布局。三大组分别统计。低段表示该 100 μs 中至少一颗 CPU 的进度低于配对分母的 90%。')
    p.save('44C-地址条件与达标范围')

def generate():
    reversals()
    vote_counts()
    pass_rates()

if __name__=='__main__':generate()
