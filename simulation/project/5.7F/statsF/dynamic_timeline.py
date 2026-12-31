#!/usr/bin/env python3
"""Plot measured first 2ms, with actual guest markers and grant witnesses."""
import argparse, csv, gzip, html, json
from pathlib import Path

CASE = 'K44-H0-XT275-H1-75-Multi12'
EPOCH = 30_000_000_000  # ps; confirmed against recorded begin_tick
US = 1_000_000

def read_windows(path, case):
    op = gzip.open if str(path).endswith('.gz') else open
    with op(path, 'rt', encoding='utf-8-sig', newline='') as f:
        rows = [r for r in csv.DictReader(f) if r['case'] == case and 1 <= int(r['slice']) <= 20]
    rows.sort(key=lambda r: int(r['slice']))
    if [int(r['slice']) for r in rows] != list(range(1, 21)):
        raise ValueError('missing or duplicated first 20 real windows')
    for n,r in enumerate(rows):
        if int(r['begin_tick']) != EPOCH+n*100*US or int(r['end_tick']) != EPOCH+(n+1)*100*US:
            raise ValueError('unexpected window epoch or boundaries')
    return rows

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--windows', type=Path, required=True)
    p.add_argument('--run', type=Path, required=True, help='actual attempt directory')
    p.add_argument('--case', default=CASE)
    p.add_argument('--out', type=Path, required=True)
    a=p.parse_args(); rows=read_windows(a.windows,a.case)
    with (a.run/'cpu2_phase.tsv').open(encoding='utf-8',newline='') as f:
        marks=list(csv.DictReader(f,delimiter='\t'))
    marks=[(int(r['actual_tick']),r['state']) for r in marks if int(r['actual_tick'])<=EPOCH+2000*US]
    if not marks or marks[0][0]<EPOCH or marks[0][1] not in ('chase','compute'):
        raise ValueError('missing recorded CPU2 state markers')
    if any(s not in ('chase','compute') for _,s in marks): raise ValueError('unknown state')
    with (a.run/'width_witness.jsonl').open(encoding='utf-8') as f:
        witness=[json.loads(line) for line in f if line.strip()]
    witness=[v for v in witness if 0 <= int(v[0]) < 2000]
    for tick,old,new,pre,post in witness:
        if not (EPOCH+int(tick)*US < int(post[0]) <= EPOCH+(int(tick)+100)*US):
            raise ValueError('invalid witness tick')
    W,H=1340,765; L,R=185,1270; scale=(R-L)/2000
    def x(us): return L+us*scale
    def txt(x0,y,s,size=13,color='#1c293d',anchor='start'):
        return f'<text x="{x0}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}">{html.escape(str(s))}</text>'
    def rect(x0,y,w,h,color,more=''):
        return f'<rect x="{x0:.2f}" y="{y}" width="{w:.2f}" height="{h}" fill="{color}" {more}/>'
    def line(x1,y1,x2,y2,color='#d5dce5',more=''):
        return f'<line x1="{x1:.2f}" y1="{y1}" x2="{x2:.2f}" y2="{y2}" stroke="{color}" {more}/>'
    b=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}"><rect width="100%" height="100%" fill="white"/><g font-family="Microsoft YaHei,Noto Sans CJK SC,Arial,sans-serif">',
       txt(30,34,'核 2 动态工作：前 2 ms 的真实执行',23),txt(30,59,a.case,14),
       txt(30,81,'每窗 100 μs；状态条按 guest 实际标记；圆点为宽度变化后实际受影响机会。',12)]
    for t in range(0,2001,100):
        xx=x(t);b.append(line(xx,100,xx,700,'#eef1f5'))
        if t%200==0:b.append(txt(xx,724,t,11,anchor='middle'))
    b += [txt(L,748,'ROI 相对时间（μs）；窗为 (左,右]，控制在边界事件后生效。',12)]
    b += [txt(20,132,'核2真实状态'),txt(20,233,'读服务 / 100μs'),txt(20,345,'最近5窗匹配'),txt(20,455,'门控宽度 / μs'),txt(20,575,'低速窗掩码'),txt(20,663,'NPU 完成块 / 窗')]
    # The initial marker may be slightly later than ROI: show the gap as unknown.
    for k,(tick,state) in enumerate(marks):
        start=(tick-EPOCH)/US;end=(marks[k+1][0]-EPOCH)/US if k+1<len(marks) else 2000
        if end>start:b.append(rect(x(start),108,(end-start)*scale,38,'#4f86b4' if state=='chase' else '#f4c66b'))
    b += [txt(185,163,'蓝：依赖读',11),txt(265,163,'黄：计算',11)]
    maxread=max(1,max(int(r['reads'+str(i)]) for r in rows for i in (0,2)))
    maxtiles=max(1,max(int(r['tiles'+str(i)]) for r in rows for i in (0,1)))
    for n,r in enumerate(rows):
        xx=x(n*100);dx=100*scale
        for i,color,off in [(0,'#829ab1',0),(2,'#106ba3',dx*.42)]:
            value=int(r['reads'+str(i)]); hh=80*value/maxread
            b.append(rect(xx+off,300-hh,dx*.38,hh,color))
        matched=int(r['matched'])
        for i,y in ((0,355),(2,378)):
            b.append(rect(xx+1,y,dx-2,16,'#0f766e' if matched&(1<<i) else '#e2e8f0'))
        v=int(r['width']); yy=520-v*5
        b.append(line(xx,yy,xx+dx,yy,'#b91c1c','stroke-width="3"'))
        b.append(txt(xx+dx/2,590,r['mask'],12,anchor='middle'))
        for i,color,off in [(0,'#3069ae',0),(1,'#d98c25',dx*.42)]:
            hh=55*int(r['tiles'+str(i)])/maxtiles
            b.append(rect(xx+off,690-hh,dx*.38,hh,color))
    b += [txt(L,320,f'灰：CPU0  蓝：CPU2；最大刻度 {maxread} 次',11),txt(L-8,368,'CPU0',11,anchor='end'),txt(L-8,391,'CPU2',11,anchor='end'),
          txt(L,411,'绿色：该核与至少一台 NPU 达匹配条件（以位掩码为准）',11),
          txt(L,540,'红线：本窗配置宽度；黑点：该次变更首次有实际受影响机会',11),
          txt(L,611,'十六进制位掩码：bit i 表示 CPU i 在该窗严格低于配对 U 的 90%',11),
          txt(L,706,f'蓝：NPU0  橙：NPU1；最大刻度 {maxtiles} 块',11)]
    for tick_value in (0,4,12,20):
        b.append(txt(L-12,524-tick_value*5,tick_value,11,anchor='end'))
    for tick,old,new,pre,post in witness:
        t=(int(post[0])-EPOCH)/US
        b.append(f'<circle cx="{x(t):.2f}" cy="{520-int(new)*5}" r="4" fill="#111827"><title>决策 {tick} μs，实际机会 {t:.3f} μs，宽度 {old}→{new} μs</title></circle>')
    b.append('</g></svg>')
    a.out.parent.mkdir(parents=True,exist_ok=True)
    a.out.write_text(''.join(b)+'\n',encoding='utf-8')
    print(f'case={a.case} windows={len(rows)} markers={len(marks)} witnesses={len(witness)} output={a.out}')
if __name__=='__main__': main()
