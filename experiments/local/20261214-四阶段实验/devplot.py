"""Data-driven plot for four development comparisons."""
from figures import *
from stage3_check import C1,C2,FIX

NAMES={C1:'单段确认',C2:'双段确认',FIX:'固定 24'}
COL={C1:BLUE,C2:TEAL,FIX:GOLD}


def development():
    v=Graph('03-吞吐与CPU短段','双段确认提高 NPU 吞吐，固定 24 周期让 CPU 更常掉速',
            '每行是一场独立的 34 ms 仿真。左边统计两台 NPU 完成量，右边统计 340 个短段中至少有一个 CPU 核跌破 90% 的段数。',h=1020)
    d=keyed('s3_results.csv',('phase','policy','mode'))
    from precision import overlay
    overlay('3',d.values())
    v.txt(68,183,'相位与仲裁',22,DIM)
    v.txt(291,183,'控制方式',22,DIM)
    v.txt(467,183,'两台 NPU 合计完成量（块）',22,DIM)
    v.txt(1090,183,'低于 90% 的段数',22,DIM)
    v.txt(1532,183,'最慢核',22,DIM,'end')
    v.txt(1532,217,'IPC 保留率',20,DIM,'end')
    for n in range(0,50001,10000):
        x=468+475*n/50000
        v.txt(x,220,'0' if not n else f'{n//10000}万',18,DIM,'middle')
        v.line(x,239,x,840)
    for n in range(0,251,50):
        x=1090+n
        v.txt(x,220,n,18,DIM,'middle')
        v.line(x,239,x,840)
    for code,(ph,pol) in enumerate(product(PHASES,(R,G))):
        yt=304+code*151
        v.txt(70,yt+8,ZH[ph]+' · '+SHORT[pol],24,weight=700)
        if code:v.line(66,yt-75,1534,yt-75)
        for i,m in enumerate((C1,C2,FIX)):
            r=d[ph,pol,m]
            assert passed(r)
            y=yt+(i-1)*42
            v.txt(291,y+7,NAMES[m],22,COL[m],weight=600)
            left=tiles(r)*475/50000
            right=int(r['low_slices'])
            v.rect(468,y-11,left,22,COL[m])
            v.txt(468+left+13,y+7,f"{tiles(r):,}",21)
            v.rect(1090,y-11,right,22,COL[m])
            v.txt(1090+right+12,y+7,right,21)
            v.txt(1532,y+7,f"{float(r['min_ipc']):.2%}",21,align="end")
    v.txt(68,895,'12 组全窗都达标。固定 24 周期的每一组均有过半数短段出现部分 CPU 性能低于门槛。',24)
    v.finish('4 核 CPU、两台 256 周期 NPU、两路 75 Hz 视频。贯穿全窗的 IPC 保留率以逐核、同窗 CPU-only 为分母。每段 100 μs。')

if __name__=='__main__':development()
