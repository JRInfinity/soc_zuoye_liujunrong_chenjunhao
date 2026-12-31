#!/usr/bin/env python3
"""Render only measured 5.7C/D summary rows as self-contained SVGs."""
import argparse, csv, html, math
from collections import Counter
from pathlib import Path

ROLES = ('F40', 'P40', 'P12', 'Boost', 'Joint', 'Zero12', 'Zero20', 'P16', 'P20')
COLORS = {'F40':'#718096','P40':'#4580ad','P12':'#6657a6','Boost':'#168c82',
          'Joint':'#dc8a26','Zero12':'#c34651','Zero20':'#994861','P16':'#495aaa','P20':'#162c59'}
HARD = ('V2-H1-75','V2-H1-90','I48-H0-XV2-75','V2-H0-XI48-75','V2-H0-XI48-90')

def esc(x): return html.escape(str(x), quote=True)
def num(x):
    try:
        z = float(x)
        return z if math.isfinite(z) else None
    except (TypeError, ValueError): return None
def txt(x,y,s,size=14,fill='#243342',anchor='start',weight='normal'):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" font-weight="{weight}">{esc(s)}</text>'
def rect(x,y,w,h,fill,stroke='none',rx=0):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}"/>'
def line(x1,y1,x2,y2,stroke='#d8e1e7',width=1,dash=''):
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{stroke}" stroke-width="{width}"'+(f' stroke-dasharray="{dash}"' if dash else '')+'/>'
def circle(x,y,r,fill,stroke='#fff'):
    return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>'
def save(path,w,h,items):
    content=(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img">\n'
      '<style>text{font-family:"Microsoft YaHei","Noto Sans CJK SC",sans-serif}</style>\n'
      +rect(0,0,w,h,'#fff')+'\n'+'\n'.join(items)+'\n</svg>\n')
    path.write_text(content,encoding='utf-8',newline='\n')

def load(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        rd=csv.DictReader(f)
        required={'input','role','group','low_slices','tiles','npu0_tiles','npu1_tiles','max_gap0_us','max_gap1_us','pass40'}
        if not rd.fieldnames or not required.issubset(rd.fieldnames):
            raise ValueError('缺少字段: '+str(sorted(required-set(rd.fieldnames or []))))
        rows=list(rd)
    data={}; extras=[]
    rolemap={r.lower():r for r in ROLES}
    for r in rows:
        role=rolemap.get(r['role'].strip().lower())
        if role is None: continue
        key=(r['input'].strip(),role)
        # HEAVY diagnostic inputs, when present, are explicitly outside the C set.
        if 'HEAVY' in key[0].upper(): extras.append(key); continue
        if key in data: raise ValueError('输入+角色不唯一: '+repr(key))
        for field in ('low_slices','tiles','npu0_tiles','npu1_tiles','max_gap0_us','max_gap1_us','pass40'):
            if num(r[field]) is None: raise ValueError(f'{key} 缺少有效 {field}')
        if num(r['pass40']) not in (0,1): raise ValueError(f'{key} pass40 不是0或1')
        data[key]=r
    inputs=sorted({k[0] for k in data})
    if not inputs: raise ValueError('没有可绘图的混跑数据')
    return data,inputs,extras

def tradeoff(out,data,inputs):
    roles=[r for r in ROLES if any((i,r) in data for i in inputs)]
    w,h=1100,690; left,top,right,bottom=100,95,900,560
    vals=[num(x['tiles']) for x in data.values()]; vmax=max(vals)*1.07
    x=lambda v:left+v/400*(right-left)
    y=lambda v:bottom-v/vmax*(bottom-top)
    p=[txt(50,39,'低速窗与 NPU 完成量：每点为一个真实输入和策略',23,weight='bold'),
       txt(50,64,'虚线为 40 / 400 窗上限；实心表示联合达标，空心表示不达标；不同输入不可直接比较吞吐',13,fill='#546878')]
    for t in range(0,401,50):
        p += [line(x(t),top,x(t),bottom,'#e6edf1'),txt(x(t),bottom+24,t,12,anchor='middle')]
    p += [line(x(40),top,x(40),bottom,'#c05252',1.5,'5,4')]
    for j in range(6):
        v=vmax*j/5; p += [line(left,y(v),right,y(v),'#e6edf1'),txt(left-9,y(v)+5,f'{v:,.0f}',12,anchor='end')]
    # A small deterministic offset separates symbols without altering the axes or measurements.
    # No offset is used here: exact coordinates remain traceable to measured values.
    for role in roles:
        for inp in inputs:
            r=data.get((inp,role))
            if r is None: continue
            passed=int(num(r['pass40']))==1
            p += [circle(x(num(r['low_slices'])),y(num(r['tiles'])),4.2,COLORS[role] if passed else '#fff',COLORS[role])]
        n=sum((i,role) in data for i in inputs)
        ix=roles.index(role); ly=118+ix*33
        p += [circle(938,ly-5,5,COLORS[role]),txt(951,ly,role+'  n='+str(n),13)]
    p += [line(left,bottom,right,bottom,'#405364'),line(left,top,left,bottom,'#405364'),
          txt((left+right)/2,630,'任一核低于 90% 的窗口数（共 400）',15,anchor='middle'),
          f'<text transform="translate(23 330) rotate(-90)" text-anchor="middle" font-size="15">两台 NPU 完成块总数</text>',
          txt(50,665,'注意：门槛还包含四核全窗 IPC 和两路视频零损失；本图不构成跨输入的收益比较。',12,fill='#607585')]
    save(out/'01_低窗与完成量.svg',w,h,p)

def matrix(out,data,inputs):
    roles=[r for r in ('F40','P40','P12','Boost','Joint','Zero12','Zero20') if any((i,r) in data for i in inputs)]
    w=1050; h=144+len(inputs)*38; x0=315; cw=96
    p=[txt(32,34,'逐输入的低速窗与联合验收',22,weight='bold'),
       txt(32,58,'上：400 窗中的低速窗数；下：同输入相对 F40 的 NPU 完成块差。绿色为联合达标，红色为未达标。',13,fill='#546878'),
       txt(32,82,'未达标时的块数差仅为原始计数，不表示合规收益；灰色表示没有数据。',13,fill='#546878')]
    for k,r in enumerate(roles): p.append(txt(x0+k*cw+40,113,r,13,anchor='middle',weight='bold'))
    for j,inp in enumerate(inputs):
        yy=124+j*38
        r0=next(data[(inp,r)] for r in roles if (inp,r) in data)
        p += [txt(32,yy+22,inp,13,weight='bold'),txt(248,yy+22,r0['group'],11,fill='#627786')]
        for k,role in enumerate(roles):
            r=data.get((inp,role)); xx=x0+k*cw
            fill='#f0f3f5' if r is None else ('#dbf1e8' if int(num(r['pass40'])) else '#fbe6e5')
            p.append(rect(xx,yy,80,32,fill,rx=4))
            p.append(txt(xx+40,yy+14,'—' if r is None else str(int(num(r['low_slices']))),13,anchor='middle',weight='bold'))
            base=data.get((inp,'F40'))
            if r is not None and base is not None:
                p.append(txt(xx+40,yy+27,f"{int(num(r['tiles'])-num(base['tiles'])):+d} 块",10,fill='#506373',anchor='middle'))
    save(out/'02_逐输入门槛.svg',w,h,p)

def hard_table(out,data):
    roles=[r for r in ('F40','P12','Boost','Joint','Zero12','Zero20','P16','P20') if any((i,r) in data for i in HARD)]
    row_h=29; w=1180; h=145+len(HARD)*(40+len(roles)*row_h)
    p=[txt(32,35,'五个困难输入：分 NPU 完成块与最长停顿',22,weight='bold'),
       txt(32,60,'同一行是一次真实运行；停顿单位为 μs，缺失角色以短横线表示。',13,fill='#546878')]
    headers=[('策略',48),('低窗',232),('达标',322),('NPU0 块',427),('NPU1 块',570),('总块',710),('NPU0 停顿',866),('NPU1 停顿',1028)]
    for t,xx in headers: p.append(txt(xx,91,t,13,weight='bold'))
    y=108
    for inp in HARD:
        p += [rect(32,y,w-64,29,'#edf3f7',rx=3),txt(42,y+20,inp,14,weight='bold')]; y+=34
        for role in roles:
            r=data.get((inp,role)); vals=['—']*7
            if r is not None:
                vals=[str(int(num(r['low_slices']))),'是' if int(num(r['pass40'])) else '否',
                      str(int(num(r['npu0_tiles']))),str(int(num(r['npu1_tiles']))),str(int(num(r['tiles']))),
                      f"{num(r['max_gap0_us']):.3f}",f"{num(r['max_gap1_us']):.3f}"]
            p += [circle(42,y+10,4,COLORS[role]),txt(54,y+15,role,13)]
            for v,xx in zip(vals,(232,322,427,570,710,866,1028)): p.append(txt(xx,y+15,v,13))
            y+=row_h
        y+=6
    save(out/'03_困难点分设备.svg',w,h,p)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--summary',type=Path,required=True,help='实测 summary.csv；同一 input/role 仅一行')
    ap.add_argument('--out',type=Path,required=True,help='输出目录')
    args=ap.parse_args(); data,inputs,extras=load(args.summary)
    args.out.mkdir(parents=True,exist_ok=True)
    tradeoff(args.out,data,inputs); matrix(args.out,data,inputs); hard_table(args.out,data)
    counts=Counter(role for _,role in data)
    print('inputs:',len(inputs),'records:',len(data),'ignored_HEAVY:',len(extras))
    print('roles:',', '.join(f'{role}={counts[role]}' for role in ROLES if counts[role]))
    print('SVG output:',args.out)
if __name__=='__main__': main()
