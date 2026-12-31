#!/usr/bin/env python3
"""Render a self-contained 16:9 classroom slide from the 30-row SOC57A summary."""
import csv
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
NAMES = {'CHASE':'指针追逐','LIGHT':'少量运算','HEAVY':'大量运算','STREAM':'连续读写','PHASE':'计算与访存交替'}
INK, NOTE, BLUE, AMBER = '#142e40', '#435d6c', '#12619a', '#b34b0a'
PASS, FAIL, RULE, PAPER = '#05664e', '#a32546', '#d3dfe4', '#f4f6f5'


def read_flag(value):
    token = str(value).strip().lower()
    if token in ('true','1','yes','pass','1.0'):
        return True
    if token in ('false','0','no','fail','0.0'):
        return False
    raise ValueError(f'Unknown pass40 value {value!r}')


def pairs(rows):
    index = {}
    for r in rows:
        key = r['program'],r['bank'],r['role']
        if key in index or int(r['segments']) != 400:
            raise ValueError(('Duplicate or wrong window count',key))
        index[key] = r
    if len(index) != 30:
        raise ValueError(f'Expected 30 runs, found {len(index)}')
    out = []
    for program in NAMES:
        for bank in ('H0','H1'):
            u,f,p = [index[program,bank,role] for role in ('U','F40','P40')]
            work_u = int(u['useful'])
            def summarize(r):
                low,tiles = int(r['low_slices']),int(r['tiles'])
                ok = read_flag(r['pass40'])
                valid = (read_flag(r['cpu_pass']) and int(r['isp_loss']) == int(r['display_loss']) == 0 and low <= 40)
                if (r['base_case'] != u['case'] or r['unit'] != u['unit'] or not 0 <= low <= 400 or
                        ok != valid or tiles != int(r['npu0_tiles'])+int(r['npu1_tiles'])):
                    raise ValueError(('Check baseline, pass or tiles',r['case']))
                work = int(r['useful']) / work_u if work_u > 0 else None
                return low,ok,tiles,work
            out.append((program,bank,summarize(f),summarize(p)))
    return out


def render(rows):
    data = pairs(rows)
    n_f = sum(f[1] for _,_,f,p in data)
    n_p = sum(p[1] for _,_,f,p in data)
    wins = sum(not f[1] and p[1] for _,_,f,p in data)
    losses = sum(f[1] and not p[1] for _,_,f,p in data)
    both = [(f[2],p[2]) for _,_,f,p in data if f[1] and p[1]]
    total_f, total_p = sum(f for f,p in both), sum(p for f,p in both)
    limit = max(80, ((max(max(f[0],p[0]) for _,_,f,p in data)+19)//20)*20)
    title = '同一程序与布局下，P40 改变了多少低速窗？'
    body = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1920 1080" width="1920" height="1080" role="img" aria-labelledby="title desc">',
        '<title id="title">'+escape(title)+'</title>',
        '<desc id="desc">十组输入的固定间隔 F40 和门控 P40。每组展示低速窗数、联合达标、两台 NPU 完成总块数和核 0 工作量保留率。只对共同达标输入报告吞吐变化。</desc>',
        '<g font-family="Noto Sans CJK SC,Microsoft YaHei,PingFang SC,Source Han Sans SC,Arial,sans-serif" style="font-variant-numeric:tabular-nums">'
    ]
    def rect(x,y,w,h,fill,r=0):
        body.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}"/>')
    def line(x,y,end,ey,col=RULE,sw=1,dash=''):
        opt = ' stroke-dasharray="'+dash+'"' if dash else ''
        body.append(f'<line x1="{x}" y1="{y}" x2="{end}" y2="{ey}" stroke="{col}" stroke-width="{sw}"{opt}/>')
    def text(x,y,t,size=22,col=INK,weight=400,align='start'):
        body.append(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{col}" text-anchor="{align}">{escape(str(t))}</text>')
    def pct(work):
        return f'{100*work:.1f}%' if work is not None else 'NA'
    def change(a,b):
        return f'{100*(b-a)/a:+.2f}%' if a else 'NA'
    rect(0,0,1920,1080,PAPER)
    rect(54,46,7,48,BLUE)
    text(80,86,title,43,INK,700)
    text(1860,81,'SoC    /    5.7A     ·     40 ms',24,NOTE,600,'end')
    text(57,143,'联合达标',25,INK,600)
    text(210,143,f'F40    {n_f} / 10',27,BLUE,700)
    text(419,143,f'P40    {n_p} / 10',27,AMBER,700)
    text(633,143,f'P40 新增 {wins} 组达标，失去 {losses} 组',24,NOTE)
    common_text = f'共同达标 {len(both)} 组'
    common_text += (f'    ·    两台合计块数变化 {change(total_f,total_p)}' if both else '    ·    无可比吞吐')
    text(1860,143,common_text,25,INK,600,'end')
    rect(45,181,1830,715,'#ffffff',12)
    left,right = 350,804
    low_x = lambda n: round(left+(right-left)*n/limit,2)
    text(74,233,'核 0 程序',22,NOTE,600)
    text(265,233,'布局',22,NOTE,600,'middle')
    text((left+right)//2,218,'低速窗数  /  400',22,INK,600,'middle')
    text(989,218,'计数与联合验收',22,INK,600,'middle')
    text(1294,218,'两台 NPU 完成块数',22,INK,600,'middle')
    text(1522,218,'共同达标',22,INK,600,'middle')
    text(1732,218,'核 0 工作量 / U',22,INK,600,'middle')
    text(1522,254,'P40 相对 F40',18,NOTE,500,'middle')
    for x in (901,1232,1668):
        text(x,254,'F40',21,BLUE,700,'middle')
    for x in (1070,1359,1796):
        text(x,254,'P40',21,AMBER,700,'middle')
    for n in (0,40,limit):
        text(low_x(n),254,('40 上限' if n==40 else str(n)),18,INK if n==40 else NOTE,600,'middle')
    rect(left,274,low_x(40)-left,610,'#edf6f1')
    line(60,273,1860,273,RULE,2)
    for x in (left,right):
        line(x,274,x,884)
    for x in (1160,1432,1607):
        line(x,195,x,881)
    for i,(name,bank,f,p) in enumerate(data):
        y = 304 + 61*i
        if i%2 == 0:
            if i:
                line(63,y-30.5,1858,y-30.5,RULE,1.5)
            text(74,y+22,name,25,INK,700)
            text(74,y+55,NAMES[name],19,NOTE)
        text(265,y+8,bank,23,INK,600,'middle')
        for mode,(low,ok,tiles,work),cy,col,tx,bx,wx in (
                ('F40',f,y-9,BLUE,897,1232,1668),('P40',p,y+9,AMBER,1066,1359,1796)):
            xx = low_x(low)
            rect(left,cy-5,xx-left,10,col,2)
            body.append(f'<circle cx="{xx}" cy="{cy}" r="5.5" fill="{col}"><title>{name} {bank} {mode} · {low} / 400</title></circle>')
            text(tx-16,y+8,low,24,col,650,'end')
            rect(tx-3,y-17,79,34,'#e0f3ea' if ok else '#fbe6eb',6)
            text(tx+36.5,y+7,'通过' if ok else '未过',19,PASS if ok else FAIL,650,'middle')
            text(bx,y+8,f'{tiles:,}',22,col,600,'middle')
            text(wx,y+8,pct(work),22,col,600,'middle')
        common = f[1] and p[1]
        text(1522,y+8,change(f[2],p[2]) if common else '—',22,INK if common else NOTE,650,'middle')
    line(low_x(40),269,low_x(40),884,'#374c56',2,'5 5')
    text(57,944,'低速窗',21,INK,700)
    text(165,944,'任一核在当窗的 IPC 低于同窗 U 的 90% 即计 1 窗。联合通过还要求低速窗不超过 40、全程各核均保留至少 90% 的 IPC、视频零丢行。',20,NOTE)
    text(57,984,'比较范围',21,INK,700)
    text(165,984,'两台块数均为 40 ms 实测值。横线表示至少一方未通过。总变化仅在共同通过输入内先分别加总，再以 F40 合计为分母。',20,NOTE)
    text(57,1024,'工作量',21,INK,700)
    text(165,1024,'按各程序 useful 计数与同程序同布局无 DMA 基准 U 的比值展示。不同程序计量单位不同，跨程序不比较工作量。',20,NOTE)
    body.extend(['</g>','</svg>',''])
    svg = '\n'.join(body)
    ET.fromstring(svg.encode('utf-8'))
    return svg


def main():
    with (HERE.parent/'tables'/'summary.csv').open(encoding='utf-8-sig',newline='') as f:
        slide=render(csv.DictReader(f))
    with (HERE/'impact.svg').open('x',encoding='utf-8',newline='') as output:
        output.write(slide)
    print('figures/impact.svg')


if __name__ == '__main__':
    main()
