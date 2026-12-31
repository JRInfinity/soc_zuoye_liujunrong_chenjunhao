"""Editable, offline scientific figures for the experiment notebook."""
from checks import *
import xml.etree.ElementTree as ET
from html import escape
from statistics import mean,median
G=HERE/'图表'
ink='#142C3B';soft='#465F6F';grid='#D5E0E5';faint='#EEF3F5'
blue='#1B639B';teal='#02776D';rust='#B6392F';ochre='#9F5409';purple='#6851A5';gray='#657F91'
white='#FFFFFF'
def fmt(x):
    return str(round(x,3))
def label(k):
    if k.startswith('fixed'):return '固定 '+k[5:]
    return {'c1':'C1','c2':'C2','c3p4':'C3 +4','c3p8':'C3 +8','c3ref':'1.30 +8','c3guard':'样本保护'}.get(k,k)

class Sheet:
    def __init__(self,w,h,tag,title,sub):
        self.w,self.h=w,h
        self.lines=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-labelledby="title desc">',
            f'<title id="title">{escape(title)}</title><desc id="desc">{escape(sub)}</desc>',
            '<style>text{font-family:"Microsoft YaHei", "Noto Sans CJK SC", "Source Han Sans SC", Arial,sans-serif;font-variant-numeric:tabular-nums}</style>']
        self.box(0,0,w,h,white)
        self.text(55,47,tag,21,teal,weight=700)
        self.text(55,102,title,38,ink,weight=700)
        self.text(55,146,sub,22,soft)
    def box(self,x,y,w,h,color,opacity=1):
        require(x>=-.5 and y>=-.5 and w>=0 and h>=0 and x+w<=self.w+.5 and y+h<=self.h+.5,'out of bounds',x,y,w,h)
        self.lines.append(f'<rect x="{fmt(x)}" y="{fmt(y)}" width="{fmt(w)}" height="{fmt(h)}" fill="{color}" opacity="{fmt(opacity)}"/>')
    def text(self,x,y,value,size=20,color=ink,anchor='start',weight=400):
        require(0<=x<=self.w and 0<=y<=self.h)
        self.lines.append(f'<text x="{fmt(x)}" y="{fmt(y)}" fill="{color}" font-size="{size}" text-anchor="{anchor}" font-weight="{weight}">{escape(str(value))}</text>')
    def line(self,x1,y1,x2,y2,color=grid,w=1.3,dash=''):
        attr=f' stroke-dasharray="{dash}"' if dash else ''
        self.lines.append(f'<line x1="{fmt(x1)}" y1="{fmt(y1)}" x2="{fmt(x2)}" y2="{fmt(y2)}" stroke="{color}" stroke-width="{w}"{attr}/>')
    def dot(self,x,y,r,color,hollow=False):
        self.lines.append(f'<circle cx="{fmt(x)}" cy="{fmt(y)}" r="{r}" fill="{white if hollow else color}" stroke="{color}" stroke-width="2.2"/>')
    def poly(self,pts,color,w=2.5):
        p=' '.join(f'{fmt(x)},{fmt(y)}' for x,y in pts)
        self.lines.append(f'<polyline points="{p}" stroke="{color}" stroke-width="{w}" fill="none" stroke-linejoin="round"/>')
    def foot(self,s1,s2=None):
        y=self.h-85 if s2 else self.h-58
        self.line(55,y,self.w-55,y)
        self.text(55,y+35,s1,19,soft)
        if s2:self.text(55,y+65,s2,19,soft)
    def save(self,name):
        G.mkdir(exist_ok=True)
        path=G/(name+'.svg')
        body='\n'.join(self.lines+['</svg>',''])
        ET.fromstring(body)
        path.write_bytes(body.encode())

def overview41():
    rows=indexed(load(OUT/'41/逐例指标.csv'),'condition','mode')
    p=Sheet(1570,1280,'4.1    /    动态负载     ·     75 Hz     ·     40 ms',
            '固定 28 周期在三种切换速度下都能守住短时目标',
            '每行是一次同时间窗混跑。先看 CPU 和视频是否达标，再看 400 个短段中有几段掉速，最后比较两台 NPU 的总完成量。')
    for x,title,anchor in [(55,'状态时长','start'),(265,'策略','start'),(520,'最慢核保留率','end'),(608,'低段数','start'),(967,'NPU 合计完成块数','start'),(1510,'最长停顿','end')]:
        p.text(x,205,title,22,ink,anchor,700)
    p.line(55,226,1515,226,ink,1.5)
    for i,d in enumerate([5000,500,100]):
        y0=262+i*303
        subset=[rows[str(d)+'us',m] for m in ('fixed24','fixed28','fixed32','fixed36','fixed40','c1','c2')]
        best=max(int(row['tiles']) for row in subset if int(row['target']))
        p.text(55,y0,f'{d:,} μs',24,blue,weight=700)
        if i==2:p.text(55,y0+35,'等于反馈间隔',18,soft)
        for j,row in enumerate(subset):
            y=y0+j*39
            passed=bool(int(row['primary']))
            target=bool(int(row['target']))
            tiles=int(row['tiles'])
            win=target and tiles==best
            low=int(row['low'])
            if win:p.box(248,y-26,1267,36,'#E4F4F1')
            if not passed:p.box(248,y-26,1267,36,'#FCEBE9')
            p.text(265,y,label(row['mode']),21,ink,weight=700 if win else 400)
            p.text(520,y,f"{float(row['rmin']):.2%}",21,ink if passed else rust,'end',700 if not passed else 400)
            p.box(582,y-17,242,13,faint)
            if low:p.box(582,y-17,242*low/320,13,rust if not target else teal)
            p.text(874,y,str(low),21,rust if not target else ink,'end',700 if not target else 400)
            p.box(953,y-17,301,13,faint)
            p.box(953,y-17,tiles/75000*301,13,teal if win else gray if not target else blue)
            p.text(1343,y,f'{tiles:,}',21,teal if win else ink,'end',700 if win else 400)
            p.text(1510,y,f"{float(row['gap']):.2f} μs",20,soft,'end')
        x=582+242*40/320
        p.line(x,y0-25,x,y0+245,ochre,1.8,'6 4')
        p.line(55,y0+265,1515,y0+265)
    p.text(55,1162,'绿色行是当前时长下符合两项要求且完成量最高的方案。红底行有核未过全窗 90% 门槛。所有视频均零丢行。',21,ink)
    p.foot('低段指任一核在 100 μs 内提交的指令数低于配对 CPU-only 的 90%。虚线为 40 段，即本研究另定的 10% 短时目标。',
           '最长停顿取两台 NPU 中较长的无完成间隔，含窗口两端。数据来自 4.1 的 21 次混跑与 3 次四核 CPU-only。')
    p.save('41-切换时长与保护代价')
if __name__=='__main__':overview41()
