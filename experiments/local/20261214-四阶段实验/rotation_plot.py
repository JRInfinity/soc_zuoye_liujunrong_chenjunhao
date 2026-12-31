"""Matched NPU 0 and NPU 1 service under the same issue periods."""
from auditlib import read,keyed,passed
from figures import Graph,INK,DIM,TEAL,BLUE,GOLD,GRID,SOFT,SHORT,ZH
from stage1_check import PHASES,R,G
from rr_check import skew
from math import ceil


def plot():
    d=keyed('warm_results.csv',('phase','track','policy','warmup'))
    rr=keyed('rr_results.csv',('phase','track'))
    v=Graph('01C-两台NPU的完成量分配','同一条回放轨迹下，两台 NPU 的进度一增一减',
         '统一用 RT 预热。左侧在同一条发出轨迹上把 RT 换成 G。右侧保留 G 的视频保护，仅改成在合格 NPU 之间轮转。',w=1640,h=860)
    v.txt(69,188,'视频相位',21,DIM)
    v.txt(210,188,'轨迹',21,DIM)
    v.txt(590,184,'G 减 RT，各台完成量变化（块）',22,INK,'middle',600)
    v.txt(920,184,'合计变化',21,DIM,'middle')
    v.txt(1300,181,'两台完成量差的绝对值 ÷ 两台总量',22,INK,'middle',600)
    v.txt(440,232,'← NPU 1 减少',20,GOLD,'middle',600)
    v.txt(735,232,'NPU 0 增加 →',20,TEAL,'middle',600)
    v.txt(920,231,'（块）',19,DIM,'middle')
    v.txt(1130,232,'G',21,BLUE,'middle',600)
    v.txt(1286,232,'G + 轮转',21,TEAL,'middle',600)
    v.txt(1487,232,'改判次数',20,DIM,'middle')
    v.line(68,251,1571,251)
    proof=keyed('rr_match.csv')
    rows=[]
    for j,(ph,tr) in enumerate((k,t) for k in PHASES for t in (R,G)):
        a,b,c=d[ph,tr,R,'common'],d[ph,tr,G,'common'],rr[ph,tr]
        assert a['slots']==b['slots']==c['slots'] and passed(a) and passed(b)
        dx,dy=(int(b['npu'+str(i)+'_tiles'])-int(a['npu'+str(i)+'_tiles']) for i in range(2))
        rows.append((ph,tr,dx,dy,b,c))
    span=max(max(a,-b) for _,_,a,b,_,_ in rows)
    u=201/span
    for j,(ph,tr,dx,dy,b,c) in enumerate(rows):
        assert dx>0>dy
        y=326+j*103
        if not j%2:
            if j:v.line(68,y-60,1571,y-60)
            v.txt(69,y,ZH[ph],24,INK,weight=600)
        v.txt(226,y,SHORT[tr],24,DIM,'middle')
        x=560
        lo,hi=x+dy*u,x+dx*u
        v.rect(lo,y-28,-dy*u,33,GOLD)
        v.rect(x,y-28,dx*u,33,TEAL)
        v.line(x,y-37,x,y+14,INK,1)
        v.txt(lo-12,y,format(dy,'d'),24,GOLD,'end',600)
        v.txt(hi+12,y,format(dx,'+d'),24,TEAL,weight=600)
        v.txt(920,y,format(dx+dy,'+d'),25,INK,'middle',600)
        v.txt(1130,y,f'{skew(b):.3f}%',24,BLUE,'middle')
        v.txt(1286,y,f'{skew(c):.3f}%',24,TEAL,'middle',600)
        v.txt(1487,y,format(int(proof[c['case']]['rr_reassignments']),','),24,DIM,'middle')
    v.line(1014,163,1014,667)
    v.rect(68,687,1504,61,SOFT)
    v.txt(84,727,'合计变化只等于两个有符号差值之和。分配是否接近，还要分别检查两台的完成量与最长无完成间隔。',23)
    msg='4 对轮转实验均通过 CPU 和视频门槛。' if all(passed(x) for x in rr.values()) else '部分轮转实验未达到门槛，详见报告。'
    v.finish('4 核，双 256 周期 NPU，75 Hz，34 ms。改判次数统计轮转规则将机会转给另一台 NPU 的次数。'+msg)


if __name__=='__main__':plot()
