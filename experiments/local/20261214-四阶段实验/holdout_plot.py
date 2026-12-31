"""Paired NPU evidence on unseen inputs. Compliant pairs keep the preregistered evaluation rule."""
from math import log10
from figures import *


def holdout():
    data=read('s4a_pairs.csv')
    retained=[r for r in data if r['group']=='unseen']
    retained.sort(key=lambda r:(int(r['fps']),r['policy']!=R,int(r['seed_index'])))
    assert len(retained)==12
    ok=[r for r in retained if r['left_pass']==r['right_pass']=='1']
    extra=sum(int(r['tile_delta'])>0 for r in ok)
    better=sum(float(r['right_gap_us'])<float(r['left_gap_us']) for r in ok)
    name='04A-新输入下的吞吐与停顿'
    assert len(ok)==extra==better==12 and all(int(t['low_delta'])>0 for t in retained)
    v=Graph(name,'双段确认提高 NPU 吞吐，也让 CPU 更常短时掉速',
            '12 对新输入全部达标。双段确认在每对中都完成了更多分块，缩短了最长停顿，同时增加了 CPU 低于门槛的短段数。',h=1120)
    data_max=max(int(r[z+'_tiles']) for r in retained for z in ('left','right'))
    clip=max(25000,ceil(data_max/5000)*5000)
    domain=[float(r[z+'_gap_us']) for r in retained for z in ('left','right')]
    assert min(domain)>0
    lo,hi=floor(log10(min(domain))),ceil(log10(max(domain)))
    def x(u):return 293+382*float(u)/clip
    def z(u):return 879+290*(log10(float(u))-lo)/(hi-lo)
    def dot(x,y,k):
        if k:
            v.rect(x-6,y-6,12,12,TEAL,f'transform="rotate(45 {x} {y})"')
        else:v.dot(x,y,BLUE,7)
    for j,word in enumerate(['单段 C1','双段 C2']):
        dot(81+j*145,178,j)
        v.txt(100+j*145,185,word,21,TEAL if j else BLUE,weight=600)
    v.txt(390,185,'每行比较同一输入。C1 超限一次即放慢 DMA，C2 连续超限两次才放慢。',21,DIM)
    v.txt(70,243,'频率 / 仲裁',21,DIM)
    v.txt(216,243,'种子',21,DIM)
    v.txt(x(0),243,'两台 NPU 总块数',22,weight=600)
    v.txt(818,243,'变化',21,DIM,'end')
    v.txt(877,243,'最长停顿（μs，对数轴）',22,weight=600)
    v.txt(1389,243,'C1 → C2（μs）',21,DIM,'end')
    v.txt(1530,243,'CPU 低段差',20,DIM,'end')
    v.txt(1530,274,'C2 − C1',18,DIM,'end')
    for a in range(0,clip+1,5000):
        v.line(x(a),293,x(a),944)
        v.txt(x(a),275,f'{a//1000}k' if a else 0,18,DIM,'middle')
    for j in range(lo,hi+1):
        v.line(z(10**j),293,z(10**j),944)
        v.txt(z(10**j),275,f'{10**j:g}',18,DIM,'middle')
    for i,r in enumerate(retained):
        y=318+i*54+(i//3)*8
        if i%3==0:
            if i:v.line(66,y-31,1534,y-31)
            v.txt(68,y+61,r['fps']+' Hz · '+SHORT[r['policy']],22,weight=700)
        v.txt(235,y+7,r['seed_index'],22,align='middle')
        for fn,field in [(x,'tiles'),(z,'gap_us')]:
            a,b=(fn(r[s+'_'+field]) for s in ('left','right'))
            v.line(a,y-4,b,y+4,'#8EABB3',3)
            dot(a,y-4,0)
            dot(b,y+4,1)
        change=f"{float(r['speedup_pct']):+.1f}%" if r['speedup_pct'] else '未达标'
        v.txt(818,y+7,change,21,INK if r['speedup_pct'] else BAD,'end',600)
        v.txt(1391,y+7,f"{float(r['left_gap_us']):.2f} → {float(r['right_gap_us']):.2f}",20,align='end')
        d=int(r['low_delta'])
        v.txt(1524,y+7,f'{d:+d}',22,INK if d<=0 else GOLD,'end')
    v.txt(68,1000,'CPU 低段指 100 μs 内任一核的 IPC 保留率低于 90%。正数表示双段确认使低段增多。',23)
    v.finish('双 256 周期 NPU，视频错开四分之一行。每次 34 ms，共 340 段。三种种子只改变指针访问顺序，RT 与 G 分别配对。')

if __name__=='__main__':holdout()
