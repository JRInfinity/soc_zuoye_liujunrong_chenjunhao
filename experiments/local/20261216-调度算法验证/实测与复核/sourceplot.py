"""Paired 4.4A views. Each row aggregates 12 pulses on one input, with no weighting by recovered work."""
from graphics import *
from sources import TOLS,sign
from fractions import Fraction

names={'a':'正常发出','b0':'停 0，不补位','b1':'停 1，不补位','r0':'停 0，允许补位','r1':'停 1，允许补位','b01':'两台都停'}
COLS=(('n0','NPU 0',blue),('n1','NPU 1',teal),('video','两路视频',gray),
      ('forced_idle','因暂停空过',ochre),('natural_idle','自然空过',grid))

def grants():
    ledger=group(load('44A/dose.csv'),'input','arm')
    cpus=group([z for z in load('44A/paired.csv') if z['w']=='100'],'input','cpu')
    p=Sheet(1570,1260,'4.4A    /    单次暂停    ·    授权来源与 CPU 进度',
            '同一台 NPU 暂停时，另一台能否补位会改变总流量',
            '每组汇总 12 个 100 μs 有效窗。左边显示共享发出机会去向，右边显示两台 NPU 的授权总数和两颗依赖读核的平均进度增量。')
    for j,(k,title,col) in enumerate(COLS):
        x=55+j*218
        p.box(x,188,26,18,col);p.text(x+37,206,title,21)
    for b,s in enumerate('DV'):
        h=270+447*b
        p.text(55,h,'D   同步 75 Hz' if not b else 'V   异步 90 Hz',26,ink,weight=700)
        p.text(1091,h,'NPU 合计',21,ink,'end',700)
        p.text(1294,h,'CPU 0',21,ink,'end',700)
        p.text(1498,h,'CPU 2',21,ink,'end',700)
        p.line(55,h+18,1515,h+18)
        for i,(arm,label) in enumerate(names.items()):
            rows=ledger[s,arm]
            total=sum(int(z['slots']) for z in rows)
            require(len(rows)==12)
            y=h+62+58*i
            x=290;w=585
            p.text(55,y,label,22,ink)
            for key,title,color in COLS:
                n=sum(int(z[key]) for z in rows)
                dx=w*n/total
                if n:p.box(x,y-19,dx,20,color)
                x+=dx
            eq(x,290+w)
            nt=sum(int(z['n0'])+int(z['n1']) for z in rows)
            p.text(1091,y,f'{nt:,}',22,ink,'end',700)
            for c,j in [('0',1294),('2',1498)]:
                gain=100*mean((int(v[arm])-int(v['a']))/int(v['u']) for v in cpus[s,c])
                p.text(j,y,'基准' if arm=='a' else f'{gain:+.2f} pp',22,
                       soft if arm=='a' else teal if gain>0 else rust if gain<0 else ink,'end')
    p.foot('停 0 / 停 1 分别只关闭 NPU 0 / NPU 1 的新授权。允许补位时，另一台若有数据请求，就可以获得原本会空过的发出机会。',
           '进度增量以同窗正常发出为参照，差值除以同窗仅四核的提交数，单位为百分点。各时点等权，授权和 DRAM 服务为不同计数。')
    p.save('44A-补位授权和进度')

def direction():
    db=load('44A/paired.csv')
    v=[r for r in db if r['w']=='100']
    p=Sheet(1600,1130,'4.4A    /    按时点检验    ·    原始地址',
        '分别暂停 NPU 0 和 NPU 1 时的 CPU 进度差',
        '格内是挡 0 减挡 1 的 CPU 进度差，单位为百分点。两次运行从同一输入开始。各时点使用过渡结束后的 100 μs。')
    p.text(55,205,'数值大于 +1 时挡 0 更好',21,teal,weight=700)
    p.text(497,205,'数值小于 −1 时挡 1 更好',21,purple,weight=700)
    p.text(970,205,'其余记为难分。判定使用未舍入值。',21,soft)
    for b,s in enumerate('DV'):
        y=265+b*390
        base=[r for r in v if r['input']==s]
        ts=sorted({int(r['t']) for r in base})
        require(len(ts)==12)
        p.text(55,y,'D    同步 75 Hz' if not b else 'V    异步 90 Hz',25,ink,weight=700)
        p.text(1542,y,'暂停起点  /  μs',20,soft,'end')
        for j,t in enumerate(ts):p.text(329+105*j,y+52,f'{t:,}',19,soft,'middle')
        seq=[('b','不补位','0'),('b','不补位','2'),('r','可补位','0'),('r','可补位','2')]
        for row,(m,f,c) in enumerate(seq):
            y1=y+99+61*row
            p.text(55,y1,'CPU '+c+'  ·  '+f,21,ink)
            for j,t in enumerate(ts):
                z,=[x for x in base if int(x['t'])==t and x['cpu']==c]
                delta=Fraction(int(z[m+'0'])-int(z[m+'1']),int(z['u']))
                judge=sign(delta)
                color={'tie':soft,'0':teal,'1':purple}[judge]
                x=329+105*j
                if judge!='tie':p.box(x-48,y1-31,96,48,color,.11)
                p.text(x,y1,f'{float(100*delta):+.2f}',20,color,'middle',700 if judge!='tie' else 400)
    p.foot('仅画 CPU 0 和 2，两颗核都运行依赖指针读。CPU 1 和 3、提前 20 / 50 μs 的方向及其后续表现可查完整对照表。',
           '方向表示两种单停谁提交更多。若两者都比正常发出慢，较好的一方也没有带来正收益。每个格的分母是同一颗核同一时段的仅四核提交数。')
    p.save('44A-逐时点方向')
if __name__=='__main__':
    grants()
    direction()
