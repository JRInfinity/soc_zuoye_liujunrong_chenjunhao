#!/usr/bin/env python3
"""Plot one actual P40 case directly from the stage timeline; no simulation."""
import argparse
import csv
import gzip
import math
from fractions import Fraction
from pathlib import Path
from make_figures import Svg

def read(path):
    op=gzip.open if str(path).endswith('.gz') else open
    with op(path,'rt',encoding='utf-8-sig',newline='') as f:
        yield from csv.DictReader(f)

def val(s):
    if s in ('','NA','None',None): return None
    v=float(Fraction(s))
    if not math.isfinite(v): raise ValueError(f'非有限值 {s}')
    return v

def number(r,k):
    try:return int(r[k])
    except (KeyError,ValueError) as exc:raise ValueError(f"{r.get('case')} 窗 {r.get('slice')}: {k} 无效") from exc

def main():
    ap=argparse.ArgumentParser(description='实际 P40 窗口的 P、门控、核进度和分设备完成数')
    ap.add_argument('--timeline',required=True,help='真实逐窗 CSV 或 CSV.gz')
    ap.add_argument('--case',required=True)
    ap.add_argument('--transitions',help='可选真实 transitions.csv，画实际 t0 标记')
    ap.add_argument('--output',required=True,help='新 SVG 路径，不覆盖已有文件')
    ap.add_argument('--begin-us',type=int,default=0)
    ap.add_argument('--end-us',type=int,default=40000)
    args=ap.parse_args()
    if not 0<=args.begin_us<args.end_us<=40000: ap.error('时间范围必须落在 0–40000 µs')
    data=[r for r in read(args.timeline) if r.get('case')==args.case]
    if len(data)!=400: raise ValueError(f'{args.case} 需要 400 段，实际 {len(data)}')
    if any(r.get('role')!='P40' for r in data): raise ValueError('仅接受真实 P40 逐窗')
    data.sort(key=lambda r:number(r,'slice'))
    if [number(r,'slice') for r in data]!=list(range(1,401)): raise ValueError('段号不完整或重复')
    points=[]
    for r in data:
        j=number(r,'slice'); begin=(j-1)*100; end=j*100
        if 'begin_us' in r and int(float(r['begin_us']))!=begin: raise ValueError(f'{j}: begin_us 错误')
        if 'end_us' in r and int(float(r['end_us']))!=end: raise ValueError(f'{j}: end_us 错误')
        ratios=[]
        for c in range(4):
            i=number(r,f'cpu{c}_inst'); n=number(r,f'cpu{c}_cycles')
            bi=number(r,f'base_cpu{c}_inst'); bn=number(r,f'base_cpu{c}_cycles')
            if min(n,bi,bn)<=0 or i<0: raise ValueError(f'{j}: CPU{c} 分母或指令无效')
            ratios.append(Fraction(i*bn,n*bi))
        p=val(r.get('P_exact') or r.get('P'))
        gate=number(r,'gate')
        if p is not None and not 0<=p<=1 or gate not in (0,1): raise ValueError(f'{j}: P/gate 无效')
        points.append((begin,end,p,gate,float(min(ratios)),number(r,'npu0'),number(r,'npu1')))
    events=[]
    if args.transitions:
        for r in read(args.transitions):
            if r.get('case')==args.case and r.get('t0_us','') not in ('','NA'):
                v=val(r['t0_us'])
                if v is not None and args.begin_us<=v<=args.end_us: events.append(v)
    visible=[p for p in points if p[1]>args.begin_us and p[0]<args.end_us]
    s=Svg(f'P40 实测时序：{args.case}',
          '每 100 µs 一窗；P 用本窗决策值，灰线是实际换链标记，核保留率由整数重算',760)
    left,right=185,1130
    def xx(t):return left+(right-left)*(t-args.begin_us)/(args.end_us-args.begin_us)
    panels=[(110,220,'P（0–1）'),(265,325,'门控开关'),(380,490,'最慢核 IPC / U'),(545,655,'每窗完成块')]
    for top,bottom,label in panels:
        s.text(45,top+15,label)
        s.line(left,bottom,right,bottom,'#94a3b8')
        for t in events:
            s.line(xx(t),top,xx(t),bottom,'#94a3b8',1,'4,4')
    for k in range(5):
        t=args.begin_us+(args.end_us-args.begin_us)*k/4
        s.text(xx(t),690,f'{t/1000:g}','axis','middle')
    s.text((left+right)/2,718,'ROI 时间（ms）','small','middle')
    def line_series(index,top,bottom,vmin,vmax,color):
        last=None
        for b,e,p,g,r,n0,n1 in visible:
            v=(p,g,r,n0,n1)[index]
            if v is None: last=None; continue
            x=xx(max(args.begin_us,min(args.end_us,(b+e)/2)))
            y=bottom-(bottom-top)*(v-vmin)/(vmax-vmin)
            if last is not None: s.line(last[0],last[1],x,y,color,1.5)
            last=(x,y)
    line_series(0,110,220,0,1,'#b45309')
    s.line(left,220-110*.85,right,220-110*.85,'#dc2626',1,'4,4');s.text(right+5,130,'0.85','axis')
    for b,e,p,g,r,n0,n1 in visible:
        if g: s.rect(xx(max(b,args.begin_us)),275,xx(min(e,args.end_us))-xx(max(b,args.begin_us)),38,'#0f766e')
    lower=min(.85,min(p[4] for p in visible)); upper=max(1.05,max(p[4] for p in visible))
    if lower==upper:upper=lower+.1
    line_series(2,380,490,lower,upper,'#2563eb')
    if lower<=.9<=upper:
        y=490-110*(.9-lower)/(upper-lower);s.line(left,y,right,y,'#dc2626',1,'4,4');s.text(right+5,y+4,'0.90','axis')
    s.text(right+5,390,f'{upper:.3f}','axis');s.text(right+5,490,f'{lower:.3f}','axis')
    ymax=max(1,max(max(p[5],p[6]) for p in visible))
    line_series(3,545,655,0,ymax,'#c2410c');line_series(4,545,655,0,ymax,'#9333ea')
    s.text(45,580,'橙：NPU0','axis',color='#c2410c');s.text(45,602,'紫：NPU1','axis',color='#9333ea')
    s.text(right+5,555,str(ymax),'axis');s.text(right+5,655,'0','axis')
    output=Path(args.output)
    if output.exists():raise FileExistsError(f'拒绝覆盖 {output}')
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(s.done(),encoding='utf-8',newline='\n')
    print(f'{output} windows={len(visible)} actual_markers={len(events)}')

if __name__=='__main__':main()
