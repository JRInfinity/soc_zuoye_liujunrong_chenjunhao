#!/usr/bin/env python3
"""5.6 result graphics; input is an explicitly normalized, audited CSV.

The --self-test option uses synthetic records in memory and writes no files.
"""
import argparse
import csv
import html
import math
from collections import Counter, defaultdict
from pathlib import Path

COLORS = {'F40':'#2563eb','F42':'#64748b','P40':'#c2410c',
          'PS40':'#9333ea','RR40':'#0f766e','Once40':'#b45309',
          'shift100':'#0f766e','shift198':'#a21caf'}
REQUIRED = {'group','input','role','case','low_slices','pass40',
            'npu0_tiles','npu1_tiles'}

def esc(x):
    return html.escape(str(x), quote=True)

def num(r, field):
    raw = r.get(field, '')
    if raw in ('', 'NA', None):
        raise ValueError(f"{r.get('case')}: 缺少 {field}")
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"{r.get('case')}: 无效 {field}")
    return value

def integer(r, field):
    val = num(r, field)
    if val != int(val):
        raise ValueError(f"{r.get('case')}: {field} 必须为整数")
    return int(val)

def validate(rows):
    if not rows:
        raise ValueError('空输入')
    if REQUIRED - rows[0].keys():
        raise ValueError('缺字段: ' + ','.join(sorted(REQUIRED-rows[0].keys())))
    seen = set()
    for r in rows:
        if r['group'] not in 'ABCD' or len(r['group']) != 1:
            raise ValueError('group 必须为 A/B/C/D')
        key = (r['group'], r['input'], r['role'])
        if key in seen:
            raise ValueError(f'重复角色 {key}')
        seen.add(key)
        if r['role']=='U':
            continue
        low = integer(r, 'low_slices')
        passed = integer(r, 'pass40')
        if not 0 <= low <= 400 or passed not in (0,1):
            raise ValueError(f'低窗或联合验收无效 {key}')
        if passed and low > 40:
            raise ValueError(f'联合通过但低窗超40 {key}')
        for f in ('npu0_tiles','npu1_tiles'):
            if integer(r, f) < 0: raise ValueError(f'负块数 {key}')
    return rows

class Svg:
    def __init__(self, title, subtitle, height):
        self.h=height
        self.lines=[f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="{height}" viewBox="0 0 1200 {height}">',
          '<rect width="100%" height="100%" fill="#fff"/>',
          '<style>text{font-family:"Microsoft YaHei","Noto Sans CJK SC",sans-serif;fill:#172033}.small{font-size:14px;fill:#526071}.axis{font-size:13px;fill:#526071}.title{font-size:25px;font-weight:700}.sub{font-size:15px;fill:#526071}</style>',
          f'<text x="48" y="42" class="title">{esc(title)}</text>',
          f'<text x="48" y="69" class="sub">{esc(subtitle)}</text>']
    def text(self,x,y,s,cls='small',anchor='start',color=None):
        style=f' style="fill:{color}"' if color else ''
        self.lines.append(f'<text x="{x:.2f}" y="{y:.2f}" class="{cls}" text-anchor="{anchor}"{style}>{esc(s)}</text>')
    def line(self,x1,y1,x2,y2,color='#dbe3eb',width=1,dash=''):
        d=f' stroke-dasharray="{dash}"' if dash else ''
        self.lines.append(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{color}" stroke-width="{width}"{d}/>')
    def rect(self,x,y,w,h,color):
        self.lines.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{max(w,0):.2f}" height="{max(h,0):.2f}" fill="{color}"/>')
    def done(self):
        return '\n'.join(self.lines+['</svg>'])+'\n'

def legend(s, roles, y=96):
    x=48
    for role in roles:
        s.rect(x,y-11,12,12,COLORS.get(role,'#475569'))
        s.text(x+18,y,role)
        x += 110

def group_plot(rows, group):
    rr=[r for r in rows if r['group']==group and r['role'] != 'U']
    if not rr: return None
    keys=list(dict.fromkeys(r['input'] for r in rr))
    roles=list(dict.fromkeys(r['role'] for r in rr))
    height=max(250,155+len(keys)*max(42,len(roles)*19))
    labels={'A':'A 开发对照：低速窗口','B':'B 同门控量错时：全窗低速窗口',
            'C':'C 静态留出：每个输入的低速窗口','D':'D 动态留出：每个输入的低速窗口'}
    s=Svg(labels[group], '每行保留全部角色；虚线为 40/400 门槛，× 为联合验收未通过',height)
    legend(s,roles)
    left,right=270,1090
    maxval=max(45,max(integer(r,'low_slices') for r in rr))
    for tick in (0,20,40,80,160,240,320,400):
        if tick>maxval and tick!=40: continue
        x=left+(right-left)*tick/maxval
        s.line(x,122,x,height-38,'#dc2626' if tick==40 else '#e8edf2',1,'4,4' if tick==40 else '')
        s.text(x,height-15,str(tick),'axis','middle')
    y=140
    by=defaultdict(dict)
    for r in rr: by[r['input']][r['role']]=r
    for key in keys:
        s.text(left-12,y+8,key,'small','end')
        for idx,role in enumerate(roles):
            r=by[key].get(role)
            if r is None: continue
            yy=y+idx*19
            v=integer(r,'low_slices')
            w=(right-left)*v/maxval
            s.rect(left,yy,w,12,COLORS.get(role,'#475569'))
            s.text(left+w+6,yy+11,f"{v}{' ×' if not integer(r,'pass40') else ''}",'axis')
        y+=max(42,len(roles)*19)
    return s.done()

def coverage_plot(rows, group):
    rr=[r for r in rows if r['group']==group and r['role']!='U']
    if not rr: return None
    roles=list(dict.fromkeys(r['role'] for r in rr))
    by=defaultdict(dict)
    for r in rr: by[r['input']][r['role']]=r
    s=Svg(f'{group} 组：覆盖与同输入吞吐配对',
          '先列全部输入的通过数；右列仅双方联合通过的同输入配对，保留配对分母',320+len(roles)*40)
    s.text(50,135,'角色','small');s.text(210,135,'通过 / 输入','small')
    reference='P40' if group=='B' else 'F40'
    s.text(430,135,f'相对 {reference} 的配对块数差 / {reference} 块数','small')
    for i,role in enumerate(roles):
        relevant=[r for r in rr if r['role']==role]
        total=len(relevant); passed=sum(integer(r,'pass40') for r in relevant)
        pairs=[(x[role],x[reference]) for x in by.values() if role in x and reference in x and integer(x[role],'pass40') and integer(x[reference],'pass40')]
        n=sum(integer(a,'npu0_tiles')+integer(a,'npu1_tiles') for a,b in pairs)
        d=sum(integer(b,'npu0_tiles')+integer(b,'npu1_tiles') for a,b in pairs)
        pairtxt=(f'{(n-d)/d*100:+.3f}%  ({len(pairs)} 对)' if d else f'NA  ({len(pairs)} 对)')
        y=172+i*40
        s.rect(50,y-12,12,12,COLORS.get(role,'#475569'));s.text(72,y,role)
        s.text(210,y,f'{passed} / {total}');s.text(430,y,pairtxt)
    s.text(50,260+len(roles)*40,'说明：联合通过包括四核全窗、两路视频与低窗；C 和 D 不合并计算。')
    return s.done()

def a_ipc_plot(rows):
    rr=[r for r in rows if r['group']=='A']
    if not rr: return None
    for r in rr:
        if num(r,'cpu0_cycles')<=0: raise ValueError(f"{r['case']}: CPU0 周期须为正")
        if integer(r,'version') not in (1,2,3,4): raise ValueError('A 版本必须为 1..4')
    rr.sort(key=lambda r:(r['layout'],integer(r,'version'),r['role']))
    s=Svg('A 开发对照：CPU0 绝对 IPC',
          '同一版本各自使用 U；不同版本包含起点、程序及状态差异，不能当作单因素因果拆分',150+len(rr)*22)
    mx=max(num(r,'cpu0_inst')/num(r,'cpu0_cycles') for r in rr)*1.12
    left,right=360,1080
    for i,r in enumerate(rr):
        y=115+i*22
        x=num(r,'cpu0_inst')/num(r,'cpu0_cycles')
        s.text(left-12,y+10,f"{r['layout']} / V{r['version']} / {r['role']}",'axis','end')
        s.rect(left,y,(right-left)*x/mx,12,COLORS.get(r['role'],'#475569'))
        s.text(left+(right-left)*x/mx+6,y+10,f'{x:.6f}','axis')
    return s.done()

def b_detail_plot(rows):
    rr=[r for r in rows if r['group']=='B' and r['role']!='U']
    if not rr: return None
    s=Svg('B 同门控时长错时：保护与实际流量',
          '集中阶段低窗采用已审计 hot_low；授权为 NPU0 + NPU1 实测新请求，不假设等流量',155+len(rr)*27)
    refs={r['input']:integer(r,'npu0_requests')+integer(r,'npu1_requests') for r in rr if r['role']=='P40'}
    if any(r['input'] not in refs for r in rr): raise ValueError('B 对照缺少同输入 P40')
    for x,heading in ((48,'场景 / 策略'),(450,'全窗低窗'),(575,'集中段低窗'),(730,'NPU 授权'),(910,'相对P40')):
        s.text(x,115,heading,'small')
    for i,r in enumerate(rr):
        y=143+i*27
        requests=integer(r,'npu0_requests')+integer(r,'npu1_requests')
        s.text(48,y,f"{r['input']} / {r['role']}",'axis',color=COLORS.get(r['role'],'#475569'))
        s.text(450,y,str(integer(r,'low_slices')),'axis')
        s.text(575,y,str(integer(r,'hot_low')),'axis')
        s.text(730,y,str(requests),'axis')
        base=refs[r['input']]
        s.text(910,y,f'{100*(requests-base)/base:+.3f}%' if base else 'NA','axis')
    return s.done()

def load(path):
    with open(path,encoding='utf-8-sig',newline='') as f:
        return validate(list(csv.DictReader(f)))

def self_test():
    import xml.etree.ElementTree as ET
    rows=[]
    for g in 'ABCD':
        for i in range(2):
            for role in ('F40','P40'):
                rows.append(dict(group=g,input=f'{g}{i}',role=role,case=f'{g}{i}-{role}',
                    low_slices=str(15+i*30),pass40=str(int(i==0)),npu0_tiles='100',npu1_tiles='110',
                    cpu0_inst='50',cpu0_cycles='100',layout='H0',version=str(i+1),
                    npu0_requests='1000',npu1_requests='1100',hot_low='9'))
    validate(rows)
    for group in 'ABCD':
        for svg in (group_plot(rows,group),coverage_plot(rows,group)):
            assert svg.startswith('<svg') and svg.rstrip().endswith('</svg>')
            assert 'nan' not in svg.lower()
            ET.fromstring(svg)
    ET.fromstring(a_ipc_plot(rows)); ET.fromstring(b_detail_plot(rows))
    try: validate(rows+[rows[0]])
    except ValueError: pass
    else: raise AssertionError('duplicate not rejected')
    print('SELF_TEST_OK: 内存合成数据；重复角色已拒绝；未写文件')

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--input',help='经审核并标准化的 UTF-8 CSV')
    ap.add_argument('--b-compare',help='B 组专用对照 CSV；提供时替换输入中的 B 组')
    ap.add_argument('--output',help='新的图表输出目录')
    ap.add_argument('--self-test',action='store_true')
    args=ap.parse_args()
    if args.self_test: self_test(); return
    if not args.input or not args.output: ap.error('需提供 --input 和 --output')
    rows=load(args.input)
    if args.b_compare:
        b=load(args.b_compare)
        if any(r['group']!='B' for r in b): raise ValueError('B 对照仅允许 group=B')
        rows=validate([r for r in rows if r['group']!='B']+b)
    out=Path(args.output)
    figures={}
    for group in 'ABCD':
        for suffix,svg in [('low',group_plot(rows,group)),('coverage',coverage_plot(rows,group))]:
            if svg is not None:
                figures[f'{group}_{suffix}.svg']=svg
    for name, svg in [('A_cpu0_ipc.svg',a_ipc_plot(rows)),('B_detail.svg',b_detail_plot(rows))]:
        if svg is not None: figures[name]=svg
    for name in figures:
        if (out/name).exists(): raise FileExistsError(f'拒绝覆盖 {out/name}')
    out.mkdir(parents=True,exist_ok=True)
    for name,svg in figures.items():
        path=out/name
        path.write_text(svg,encoding='utf-8',newline='\n')
        print(path)

if __name__=='__main__': main()
