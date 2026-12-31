"""Make self-contained publication figures from the independently checked CSVs."""
from html import escape
from pathlib import Path
from math import floor,ceil
from collections import defaultdict
from itertools import product
from auditlib import ROOT,read,keyed,gap,tiles,passed
from stage1_check import R,G,S,PHASES

FIG=ROOT/'图表'
INK='#132937'
DIM='#486171'
GRID='#D4E0E4'
BLUE='#265992'
TEAL='#007760'
GOLD='#AD5700'
BAD='#AB3329'
PAPER='#FFFFFF'
SOFT='#F1F6F7'
COLOR={R:BLUE,G:TEAL,S:GOLD}
SHORT={R:'RT',G:'G',S:'S'}
ZH={'original':'原相位','half':'半行错开','quarter':'四分之一行'}


class Graph:
    def __init__(self,name,title,summary,w=1600,h=930):
        self.name=name
        self.w,self.h=w,h
        self.d=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-labelledby="t d">',
                f'<title id="t">{escape(title)}</title><desc id="d">{escape(summary)}</desc>',
                '<style>text{font-family:"Microsoft YaHei","Noto Sans CJK SC","DengXian","SimHei",sans-serif;font-variant-numeric:tabular-nums}</style>']
        self.rect(0,0,w,h,PAPER)
        self.txt(66,75,title,42,weight=700)
        self.txt(68,124,summary,24,DIM)

    def txt(self,x,y,s,size=23,color=INK,align="start",weight=400,attrs=''):
        self.d.append(f'<text x="{x:.2f}" y="{y:.2f}" fill="{color}" font-size="{size}" font-weight="{weight}" text-anchor="{align}" {attrs}>{escape(str(s))}</text>')

    def rect(self,x,y,w,h,fill,attrs=''):
        assert w>=0 and h>=0
        self.d.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{fill}" {attrs}/>')

    def line(self,x1,y1,x2,y2,color=GRID,sw=1.3,attrs=""):
        self.d.append(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{color}" stroke-width="{sw}" {attrs}/>')

    def path(self,pts,col,sw=2.8,attrs=''):
        seq=' '.join(f"{x:.2f},{y:.2f}" for x,y in pts)
        self.d.append(f'<polyline points="{seq}" fill="none" stroke="{col}" stroke-width="{sw}" stroke-linejoin="round" {attrs}/>')

    def dot(self,x,y,col,r=6,attrs=""):
        self.d.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="{col}" {attrs}/>')

    def finish(self,note):
        self.line(66,self.h-81,self.w-66,self.h-81)
        self.txt(67,self.h-33,note,20,DIM)
        FIG.mkdir(exist_ok=True)
        path=FIG/(self.name+'.svg')
        path.write_text('\n'.join(self.d+['</svg>'])+'\n',encoding='utf-8')
        print(path.name)

def cross():
    d=keyed('s1_results.csv',('phase','track','policy'))
    v=Graph('01-同轨迹换仲裁','固定 DMA 发出机会后，更换仲裁只差 0 至 2 块',
            '每组两条横柱使用同一份 CPU 反馈记录。RT 优先服务视频，G 根据时间余量选择设备，并检查两路视频能否赶上截止时刻。')
    x0=450
    w=798
    v.txt(68,189,'两路视频',21,DIM)
    v.txt(245,189,'间隔来源',21,DIM)
    v.txt(378,189,'仲裁',21,DIM)
    v.txt(x0,189,'两台 NPU 合计完成量（块）',21,DIM)
    v.txt(1532,189,'单台最长停顿（μs）',21,DIM,'end')
    for tick in range(0,20001,5000):
        x=x0+w*tick/20000
        v.line(x,236,x,762)
        v.txt(x,221,f'{tick:,}',19,DIM,'middle')
    for h,ph in enumerate(PHASES):
        center=355+h*270
        v.txt(68,center-4,ZH[ph],27,weight=700)
        v.txt(68,center+29,'约 0.617 μs' if not h else '约 6.173 μs',20,DIM)
        if h:v.line(66,490,1534,490)
        for k,tr in enumerate([R,G]):
            y=center+(-62 if not k else 62)
            v.txt(249,y+6,SHORT[tr]+' 轨迹',23,weight=600)
            for i,pol in enumerate((R,G)):
                yy=y+(-21 if i==0 else 21)
                r=d[ph,tr,pol]
                assert passed(r)
                n=tiles(r)
                width=w*n/20000
                v.txt(380,yy+7,SHORT[pol],21,COLOR[pol],weight=700)
                v.rect(x0,yy-12,width,24,COLOR[pol])
                v.txt(x0+width+12,yy+8,f'{n:,}',22,weight=600)
                v.txt(1515,yy+8,f'{gap(r):.3f}',22,align='end')
    v.txt(68,806,'按间隔来源分组后，总量接近。即便总量相同，单台 NPU 等待下一次完成的最长时间仍会改变。',24)
    v.finish('75 Hz，双 NPU 每块 256 周期，计量 34 ms。8 组均满足四核全窗 IPC 保留率至少 90%，且两路视频零丢行。各策略独立预热。')


if __name__=="__main__":
    cross()
