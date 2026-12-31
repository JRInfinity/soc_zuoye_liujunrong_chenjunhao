#!/usr/bin/env python3
"""Render SOC57B classroom SVGs. Usage: python figures/classroom.py [summary.csv] [windows.csv.gz]."""
import csv, gzip, html, math, sys
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree as ET

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
PROGRAMS=['CHASE','LIGHT','HEAVY','STREAM','PHASE']
NAMES=['指针追逐','少量运算','大量运算','连续读写','计算与访存交替']
ROLES=['F40','P40','P8','P12','Relax','Boost','Joint']
LABEL={'F40':'全开','P40':'原版 4','P8':'固定 8','P12':'固定 12','Relax':'放宽','Boost':'加强','Joint':'联合'}
INK='#142e40'; NOTE='#435d6c'; BLUE='#12619a'; AMBER='#b34b0a'; GREEN='#05664e'; RED='#a32546'; RULE='#d3dfe4'; PAPER='#f4f6f5'
def flag(s):
    s=str(s).strip().lower()
    if s in ('1','true','yes','pass','1.0'): return True
    if s in ('0','false','no','fail','0.0'): return False
    raise ValueError('Invalid pass40: '+s)
def read(path):
    op=gzip.open if str(path).endswith('.gz') else open
    with op(path,'rt',encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
class SVG:
    def __init__(self,w,h,title):
        self.parts=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img">',f'<title>{html.escape(title)}</title>','<g font-family="Noto Sans CJK SC,Microsoft YaHei,PingFang SC,Arial,sans-serif" style="font-variant-numeric:tabular-nums">']
        self.rect(0,0,w,h,PAPER)
    def rect(self,x,y,w,h,c,r=0): self.parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{c}"/>')
    def text(self,x,y,s,z=20,c=INK,weight=400,anchor='start'):
        self.parts.append(f'<text x="{x}" y="{y}" font-size="{z}" fill="{c}" font-weight="{weight}" text-anchor="{anchor}">{html.escape(str(s))}</text>')
    def line(self,x1,y1,x2,y2,c=RULE,sw=1): self.parts.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{c}" stroke-width="{sw}"/>')
    def finish(self):
        s='\n'.join(self.parts+['</g></svg>'])+'\n'; ET.fromstring(s); return s

def matrix(rows):
    d={}
    for r in rows:
        key=(r['program'],r['bank'],r['role'])
        if key in d: raise ValueError('Duplicate '+str(key))
        d[key]=r
    expected={(p,b,r) for p in PROGRAMS for b in ('H0','H1') for r in ['U']+ROLES}
    missing=expected-set(d)
    if missing: raise ValueError('Missing matrix entries: '+str(sorted(missing)))
    for key in expected:
        r=d[key]
        if int(r['segments'])!=400: raise ValueError('Wrong segments '+str(key))
        if key[2]!='U':
            low=int(r['low_slices']); tiles=int(r['tiles'])
            if tiles!=int(r['npu0_tiles'])+int(r['npu1_tiles']) or not 0<=low<=400: raise ValueError('Counter mismatch '+str(key))
            ok=flag(r['cpu_pass']) and int(r['isp_loss'])==int(r['display_loss'])==0 and low<=40
            if flag(r['pass40'])!=ok or r['base_case']!=d[key[0],key[1],'U']['case']: raise ValueError('Pass/baseline mismatch '+str(key))
    s=SVG(1920,1080,'SOC 5.7B 全矩阵：性能约束与 NPU 完成量')
    s.rect(54,44,7,48,BLUE); s.text(80,83,'同一输入下，保护力度如何改变低速与进度？',41,INK,700)
    s.text(1860,81,'SoC  /  5.7B · 开发集',23,NOTE,600,'end')
    s.text(60,133,'每格：低速窗 / 400  ·  两台 NPU 完成块；颜色标示联合验收',23,NOTE)
    s.text(60,167,'联合验收：四核全窗 ≥ 90%  ·  视频零失约  ·  低速窗 ≤ 40；保留所有失败点',21,NOTE)
    s.rect(46,190,1828,776,'white',12)
    x0=285; col=220; y0=275; rh=64
    s.text(75,250,'CPU0 程序 / 布局',21,NOTE,600)
    for j,role in enumerate(ROLES):
        x=x0+j*col+col/2
        count=sum(flag(d[p,b,role]['pass40']) for p in PROGRAMS for b in ('H0','H1'))
        s.text(x,231,role+' · '+LABEL[role],21,BLUE if role in ('F40','P40') else INK,700,'middle')
        s.text(x,257,f'达标 {count} / 10',18,NOTE,500,'middle')
    for i,(p,b) in enumerate((p,b) for p in PROGRAMS for b in ('H0','H1')):
        y=y0+i*rh
        if i%2==0: s.rect(58,y-4,1804,rh*2,'#f8fafb',5)
        s.text(76,y+33,NAMES[PROGRAMS.index(p)],21,INK,600); s.text(239,y+33,b,20,NOTE,600,'middle')
        for j,role in enumerate(ROLES):
            r=d[p,b,role]; ok=flag(r['pass40']); x=x0+j*col
            s.rect(x+5,y,210,55,'#e5f4ee' if ok else '#fbecef',5)
            s.text(x+15,y+24,f"{r['low_slices']} 窗  {'通过' if ok else '失败'}",19,GREEN if ok else RED,700)
            s.text(x+15,y+46,f"NPU 合计 {int(r['tiles']):,}",17,NOTE)
    s.text(62,1018,'P8 / P12：每 20 μs 前 8 / 12 μs 轮流限制一台；Relax 只放宽，Boost 只加强，Joint 同时具备。',21,NOTE)
    s.text(62,1051,'每一格均为独立实测；不同达标子集不作吞吐比值。',20,NOTE)
    return s.finish()

def timeline(rows,n=30):
    cases=[f'PHASE-{b}-{r}' for b in ('H0','H1') for r in ('P40','Joint')]
    groups={c:[] for c in cases}
    for row in rows:
        if row['case'] in groups and 1<=int(row['slice'])<=n: groups[row['case']].append(row)
    for case, rs in groups.items():
        rs.sort(key=lambda r:int(r['slice']))
        if [int(r['slice']) for r in rs]!=list(range(1,n+1)): raise ValueError('Missing or duplicate slices '+case)
    s=SVG(1920,1160,'PHASE 前 3 ms：实际限速与核 0 活动')
    s.rect(54,44,7,48,BLUE); s.text(80,83,'PHASE：原版与联合策略的真实窗口',40,INK,700)
    s.text(60,129,f'前 {n} 个 100 μs 窗；P 为窗末值；掩码对应同窗 CPU 低速核，非控制输入。',22,NOTE)
    x0=310; dx=49; legend={'compute':'#dceaf4','mixed':'#ffebc8','stream':'#dff1e8'}
    for g,case in enumerate(cases):
        y=185+g*222; s.rect(48,y-22,1824,201,'white',9); s.text(67,y+5,case,22,INK,700)
        for label,off in [('状态',38),('限速 μs',75),('读服务 / 目标',112),('P / 低核',149)]: s.text(76,y+off,label,17,NOTE,500)
        for i,r in enumerate(groups[case]):
            x=x0+i*dx; state=r['cpu0_state']
            if state not in legend: raise ValueError('Unknown state '+state)
            s.rect(x,y+15,dx-2,28,legend[state],2)
            s.text(x+(dx-2)/2,y+35,str(i+1),12,NOTE,400,'middle')
            s.text(x+(dx-2)/2,y+76,r['width'],14,BLUE,600,'middle')
            s.text(x+(dx-2)/2,y+111,r['reads0']+'/'+r['targets0'],9,INK,400,'middle')
            p=r['P']; p=p if p in ('','NA','na') else f'{float(Fraction(p)):.2f}'
            s.text(x+(dx-2)/2,y+147,(p or 'NA')+'/'+r['mask'],12,RED if int(r['mask'],16) else NOTE,400,'middle')
    s.text(64,1109,'状态：蓝 = 计算  ·  米 = 跨界  ·  绿 = 流式；每格为实测，P 数值图中保留两位小数。',20,NOTE)
    return s.finish()

def self_test():
    rows=[]
    for p in PROGRAMS:
        for b in ('H0','H1'):
            for role in ['U']+ROLES:
                rows.append(dict(program=p,bank=b,role=role,case=f'{p}-{b}-{role}',segments='400',low_slices='41' if role=='P12' else '3',tiles='30',npu0_tiles='10',npu1_tiles='20',cpu_pass='1',isp_loss='0',display_loss='0',pass40='0' if role=='P12' else '1',base_case=f'{p}-{b}-U'))
    wr=[]
    for b in ('H0','H1'):
        for role in ('P40','Joint'):
            for i in range(1,31): wr.append(dict(case=f'PHASE-{b}-{role}',slice=str(i),width='4',reads0='12',targets0='50',P='24/107',mask='0',cpu0_state='compute'))
    matrix(rows); timeline(wr); print('Synthetic matrix and timeline: PASS')
if __name__=='__main__':
    if sys.argv[1:]==['--self-test']: self_test()
    else:
        summary=Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/'tables'/'summary.csv'
        windows=Path(sys.argv[2]) if len(sys.argv)>2 else ROOT/'windows.csv.gz'
        (HERE/'matrix.svg').write_text(matrix(read(summary)),encoding='utf-8')
        (HERE/'phase_timeline.svg').write_text(timeline(read(windows)),encoding='utf-8')
        print('Wrote',HERE/'matrix.svg',HERE/'phase_timeline.svg')
