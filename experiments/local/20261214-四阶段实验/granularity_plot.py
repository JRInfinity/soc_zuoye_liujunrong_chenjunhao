"""Static figure. Exposure to pacing and start-state controls on the actual trials."""
from itertools import product
from auditlib import keyed,read,tiles
from figures import Graph,INK,BLUE,TEAL,GOLD,DIM,GRID,SOFT,SHORT,ZH
from stage1_check import R,G,PHASES


def plot():
    results=keyed('gran_results.csv')
    paths=keyed('gran_path.csv',('cycles','phase','policy'))
    order=[(c,ph,p) for c,ph,p in product(('256','47'),PHASES,(R,G))]
    assert len(order)==8 and all(x['all_pass']=='1' for x in paths.values())
    a=Graph('04D-按行与整块的同节奏对照','相同节奏下，按行和整块完成量接近',
            '整块闭环采用单段确认。按行回放沿用整块的发出机会，按行闭环由 CPU 的等待情况决定下一段间隔。',w=1650,h=1040)
    for x,t in [(66,'每块计算'),(214,'视频相位'),(370,'仲裁')]:a.txt(x,191,t,21,DIM)
    for x,t in [(560,'整块'),(765,'按行回放'),(931,'按行闭环')]:
        a.txt(x,191,t,22,INK,'end',600)
    a.txt(1265,178,'闭环差值（块）',22,INK,'middle',600)
    a.txt(1265,210,'按行减整块',19,DIM,'middle')
    a.txt(1580,181,'发出机会差',21,DIM,'end')
    a.txt(1580,211,'（次）',20,DIM,'end')
    a.txt(560,219,'基准块数',18,DIM,'end')
    a.txt(765,219,'块数（差值）',18,DIM,'end')
    a.txt(931,219,'块数',18,DIM,'end')
    x0=1175
    scale=0.0184
    for j,k in enumerate(order):
        c,ph,p=k
        z=paths[k]
        x,u,y=(results[z[a]] for a in ('block','row_replay','row'))
        h=281+73*j+(37 if j>3 else 0)
        if j in (0,4):
            a.line(65,h-47,1584,h-47,GRID,2)
            a.txt(66,h,c+' 周期',25,INK,weight=600)
        if j%2==0:
            a.txt(214,h,ZH[ph],23)
            if j in (2,6):a.line(208,h-45,1584,h-45)
        a.txt(370,h,SHORT[p],23,DIM)
        a.txt(560,h,format(tiles(x),','),24,INK,'end')
        fixed=int(z['total_fixed'])
        diff=f'{fixed:+,}' if fixed else '0'
        a.txt(765,h,format(tiles(u),',')+'（'+diff+'）',23,BLUE,'end')
        a.txt(931,h,format(tiles(y),','),24,INK,'end')
        delta=int(z['total_live'])
        dx=int(z['slots_live'])
        assert tiles(y)-tiles(x)==delta and tiles(u)-tiles(x)==fixed and abs(delta)<10000
        a.line(x0,h-29,x0,h+13,DIM,1.2)
        if delta:
            col=TEAL if delta>0 else GOLD
            target=x0+scale*delta
            a.rect(min(x0,target),h-21,abs(x0-target),23,col)
            a.txt(target+10 if delta>0 else target-10,h,format(delta,'+,d'),22,col,'start' if delta>0 else 'end',600)
        else:
            a.dot(x0,h-9,BLUE,4)
            a.txt(x0+12,h,0,21,DIM)
        a.txt(1580,h,format(dx,'+,d') if dx else '0',22,DIM,'end')
    a.rect(65,882,1519,58,SOFT)
    a.txt(83,920,'回放保持每段发出机会不变。闭环同时改变了机会数量和时刻，不能据此认定每行都更早写回。',23,INK,weight=500)
    a.finish('4 CPU + 2 NPU + ISP + Display　·　75 Hz，34 ms。各粒度自预热开始生效。仅比较同一计算时长，所有配对通过 CPU 与视频门槛。')


if __name__=='__main__':plot()
