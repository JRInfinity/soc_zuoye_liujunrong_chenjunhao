"""Matched original-address runs from validation batches a..d. Shared numeric scale per column."""
from graphics import *

def figure():
    records=load(OUT/'跨批/同配置复核原件.csv')
    summary=indexed(load(OUT/'跨批/覆盖和约束后可比完成量.csv'),'group','mode','budget')
    measured=[r for r in records if r['stage'] in ('42V','43C')]
    mode_names=[('fixed24','固定 24'),('fixed28','固定 28'),('c2','C2 两段确认'),('c3p8','C3 严重 +8')]
    p=Sheet(1570,1135,'跨批复核    /    4.2V + 4.3C    ·    a 至 d 四种访问顺序',
       'CPU 1 和 3 同时切换时，两种反馈都超出短时预算',
       '每个点对应一种输入，计量 40 ms。横轴为至少一颗 CPU 核低于 90% 的 100 μs 段数。每组 8 个输入均达到四核全窗和视频要求。')
    p.box(55,188,27,19,teal)
    p.text(94,207,'低段 ≤ 40',21,ink)
    p.box(280,188,27,19,rust)
    p.text(319,207,'低段 > 40',21,ink)
    p.text(1510,207,'最右为 8 次运行的实测完成数合计，含短时未达标的运行',21,soft,'end')
    lo=332;hi=1060
    px=lambda u:lo+u*(hi-lo)/130
    for i,phase in enumerate('SA'):
        y=272+365*i
        p.text(55,y,('同步切换    ·    同在 50 μs 切换','异步切换    ·    分别在 50 和 300 μs 切换')[i],24,ink,weight=700)
        p.text(1242,y,'两项均达标',21,ink,'end',700)
        p.text(1505,y,'两台 NPU 合计块数',21,ink,'end',700)
        p.line(55,y+16,1510,y+16)
        for t in [0,20,40,60,80,100,120]:
            p.line(px(t),y+54,px(t),y+304,ochre if t==40 else grid,1.8 if t==40 else 1,'5 4' if t==40 else '')
            p.text(px(t),y+45,str(t),19,ochre if t==40 else soft,'middle',700 if t==40 else 400)
        for j,(mode,name) in enumerate(mode_names):
            h=y+81+j*63
            q=summary['a_d_'+phase,mode,'40']
            p.text(55,h+7,name,23,ink,weight=700 if mode=='fixed28' else 400)
            series=sorted(int(z['low']) for z in measured if z['mode']==mode and z['phase']==phase)
            require(len(series)==8 and max(series)<130)
            # Keep each point at its measured x. Stack vertically for identical or close values.
            last=[];bands=(0,1,-1,2,-2,3,-3,4)
            for x in series:
                offset=next(dp for dp in bands if all(abs(px(before)-px(x))>11 or abs(new-dp)>=1 for before,new in last))
                last.append((x,offset))
            mid=(min(z[1] for z in last)+max(z[1] for z in last))/2
            require(max(abs(dp-mid) for _,dp in last)*12<=24)
            for v,dp in last:p.dot(px(v),h+(dp-mid)*12,4.6,teal if v<=40 else rust)
            p.text(1242,h+7,q['covered']+' / 8',23,teal if q['all_ok']=='1' else rust,'end',700)
            p.text(1505,h+7,format(int(q['raw_tiles_all_inputs']),','),23,ink,'end')
        p.line(55,y+309,1510,y+309)
    p.text(55,1002,'同步组的 3,200 个区间中，C3 没有一次触发严重分支。每个输入的 400 个发出间隔都与 C2 相同。',23,teal,weight=700)
    p.foot('a、b 来自 4.2V，c、d 来自 4.3C。每组按四种种子与 75 / 90 Hz 组合。每 500 μs 换一次状态。近邻点仅上下错开，横坐标为原始整数。',
           '固定档仅列 24 和 28 两个主要对照，32 / 36 / 40 见完整表。每种输入关闭 DMA 单独取得四核分母，该分母仅用于离线评价。')
    p.save('汇总-同步与异步')
if __name__=='__main__':figure()
