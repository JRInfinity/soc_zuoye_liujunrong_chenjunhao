#!/usr/bin/env python3
"""Render actual 5.7F summary data as standalone SVG, using only stdlib."""
import argparse
import csv
import html
import math
from pathlib import Path

ROLES = ('U', 'F40', 'P40', 'P12', 'Zero20', 'Multi12')
COLORS = {'F40':'#94a3b8','P40':'#a78bfa','P12':'#2563eb','Boost':'#d97706',
          'Joint':'#b45309','Zero12':'#64748b','Zero20':'#0891b2','Multi12':'#be123c'}

def esc(s): return html.escape(str(s), quote=True)
def txt(x,y,s,size=13,fill='#182235',anchor='start',extra=''):
    return f'<text x="{x}" y="{y}" fill="{fill}" font-size="{size}" text-anchor="{anchor}" {extra}>{esc(s)}</text>'
def line(x1,y1,x2,y2,color='#dbe3ed',extra=''):
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" {extra}/>'
def document(width,height,body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">'
            '<rect width="100%" height="100%" fill="white"/>'
            '<g font-family="Microsoft YaHei,Noto Sans CJK SC,Arial,sans-serif">'+''.join(body)+'</g></svg>\n')
def num(row,key):
    try: v=float(row[key])
    except (KeyError,ValueError,TypeError): raise ValueError(f"{row.get('case')}: invalid {key}")
    if not math.isfinite(v): raise ValueError(f"{row.get('case')}: nonfinite {key}")
    return v
def read(path,preview):
    with path.open(encoding='utf-8-sig',newline='') as f: rows=list(csv.DictReader(f))
    required={'input','role','group','segments','low_slices','tiles','max_gap0_us','max_gap1_us','pass40'}
    if not rows or not required.issubset(rows[0]): raise ValueError('empty table or required columns missing')
    data={}; order=[]
    for r in rows:
        key=(r['input'],r['role'])
        if key in data: raise ValueError(f'duplicate {key}')
        if r['role'] not in ROLES: raise ValueError(f'unknown role {key}')
        if r['input'] not in order: order.append(r['input'])
        if r['segments']!='400': raise ValueError(f'wrong segment count {key}')
        if r['role']!='U':
            for k in ('low_slices','tiles','max_gap0_us','max_gap1_us'): num(r,k)
            if r['pass40'] not in ('0','1'): raise ValueError(f'invalid pass40 {key}')
        data[key]=r
    missing=[(i,r) for i in order for r in ROLES if (i,r) not in data]
    if not preview and (len(order)!=24 or missing):
        raise ValueError(f'expected 24 inputs and 6 roles each; got {len(order)}, missing={missing[:8]}')
    if preview: print(f'PREVIEW ONLY: inputs={len(order)} missing={len(missing)}')
    return data,order

def lows(data,order):
    roles=[r for r in ('F40','P40','P12','Zero20','Multi12') if any((i,r) in data for i in order)]
    width=1200; left=285; right=1125; top=112; step=29; height=top+len(order)*step+75
    maxv=max([40]+[num(data[(i,r)],'low_slices') for i in order for r in roles if (i,r) in data]); scale=(right-left)/max(50,math.ceil(maxv/10)*10)
    b=[txt(30,35,'各输入的 CPU 低速窗口',23),txt(30,60,'400 × 100 μs；任一核严格低于同窗 U 的 90% 计一窗。阴影标注 dual 分组。',13)]
    for n,r in enumerate(roles): b += [f'<circle cx="{45+n*180}" cy="83" r="5" fill="{COLORS[r]}"/>',txt(56+n*180,88,r,13)]
    tick_step=max(10,math.ceil(maxv/80)*10)
    for v in range(0,int((right-left)/scale)+1,tick_step):
        x=left+v*scale;b += [line(x,top-12,x,top+len(order)*step,'#e8edf3'),txt(x,height-29,v,11,anchor='middle')]
    x=left+40*scale;b += [line(x,top-16,x,top+len(order)*step,'#b91c1c','stroke-dasharray="5 4"'),txt(x+5,height-48,'40 窗门槛',11,'#b91c1c')]
    for n,i in enumerate(order):
        y=top+n*step
        if data.get((i,'U'), {}).get('group')=='dual': b.append(f'<rect x="20" y="{y-11}" width="1140" height="{step}" fill="#f1f5f9"/>')
        b.append(txt(left-14,y+5,i,12,anchor='end'))
        for r in roles:
            if (i,r) in data:
                v=num(data[(i,r)],'low_slices'); b.append(f'<circle cx="{left+v*scale:.2f}" cy="{y}" r="5" fill="{COLORS[r]}" stroke="white" stroke-width="1"/>')
    b.append(txt((left+right)/2,height-6,'低速窗口数（≤40 是联合门槛的一部分）',12,anchor='middle'))
    return document(width,height,b)

def paired(data,order,metric):
    comparators=[r for r in ('Zero20','P12','P40','F40') if any((i,r) in data for i in order)]
    # Pairwise inclusion is determined solely by the reported joint pass40 flag.
    items=[]
    for ref in comparators:
        for i in order:
            if (i,'Multi12') not in data or (i,ref) not in data: continue
            a=data[(i,'Multi12')]; z=data[(i,ref)]
            if a['pass40']!='1' or z['pass40']!='1': continue
            if metric=='tiles': v=num(a,'tiles')-num(z,'tiles')
            else: v=max(num(a,'max_gap0_us'),num(a,'max_gap1_us'))-max(num(z,'max_gap0_us'),num(z,'max_gap1_us'))
            items.append((ref,i,v,a.get('group')=='dual'))
    span=max([1]+[abs(x[2]) for x in items]); span=math.ceil(span/(100 if metric=='tiles' else 1))*(100 if metric=='tiles' else 1)
    w=1200; left=325; right=1120; center=(left+right)/2; top=105; step=21
    height=max(210,top+len(items)*step+65); title='NPU 两台完成块数差' if metric=='tiles' else '两台中较长的无完成间隔差（μs）'
    b=[txt(30,35,'共同达标配对：Multi12 − 对照',23),txt(30,60,title+'；仅纳入两侧均满足 CPU、视频与 ≤40 窗门槛的同输入。',13),line(center,top-15,center,height-45,'#475569')]
    if not items: b.append(txt(30,140,'没有可绘制的共同达标配对；未以未达标数据替代。',15))
    for n,(ref,i,v,dual) in enumerate(items):
        y=top+n*step
        if dual: b.append(f'<rect x="20" y="{y-11}" width="1140" height="{step}" fill="#f1f5f9"/>')
        x=center+v/span*(right-left)/2
        b += [txt(left-70,y+4,ref+' / '+i,11,anchor='end'),line(center,y,x,y,COLORS[ref],'stroke-width="2"'),
              f'<circle cx="{x:.2f}" cy="{y}" r="4" fill="{COLORS[ref]}"/>',txt(x+(7 if v>=0 else -7),y+4,f'{v:+.3f}' if metric!='tiles' else f'{v:+.0f}',10,anchor='start' if v>=0 else 'end')]
    b += [txt(left,height-16,f'−{span:g}',11,anchor='middle'),txt(center,height-16,'0',11,anchor='middle'),txt(right,height-16,f'+{span:g}',11,anchor='middle')]
    return document(w,height,b),len(items)

def coverage(data, order):
    roles = [r for r in ROLES if r != 'U']
    w, h = 1040, 330
    b = [txt(30,35,'独立输入：联合门槛覆盖',23),
         txt(30,60,'每核全窗 IPC ≥ 同输入 U 的 90%，视频零损失且低速窗口 ≤40；缺失不计达标。',13)]
    for n,role in enumerate(roles):
        got=[data[(i,role)] for i in order if (i,role) in data]
        passed=sum(x['pass40']=='1' for x in got)
        y=105+n*42
        b.extend([txt(35,y+5,role,14),f'<rect x="145" y="{y-12}" width="{passed*24}" height="20" fill="{COLORS[role]}"/>',
                  txt(155+passed*24,y+4,f'{passed} / {len(got)}（输入总数 {len(order)}）',13)])
    return document(w,h,b)

def main():
    p=argparse.ArgumentParser();p.add_argument('summary',type=Path);p.add_argument('--out',type=Path,required=True);p.add_argument('--preview',action='store_true');a=p.parse_args()
    data,order=read(a.summary,a.preview); a.out.mkdir(parents=True,exist_ok=True)
    (a.out/'low_windows.svg').write_text(lows(data,order),encoding='utf-8')
    (a.out/'coverage.svg').write_text(coverage(data,order),encoding='utf-8')
    counts={}
    for metric in ('tiles','gap'):
        svg,n=paired(data,order,metric);(a.out/f'paired_{metric}.svg').write_text(svg,encoding='utf-8');counts[metric]=n
    print(f'inputs={len(order)} rows={len(data)} paired_tiles={counts["tiles"]} paired_gap={counts["gap"]} out={a.out}')
if __name__=='__main__': main()
