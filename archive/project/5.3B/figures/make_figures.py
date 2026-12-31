#!/usr/bin/env python3
"""Render preregistered 5.3B results; no external modules or simulation."""
import csv, html, math
from fractions import Fraction
from pathlib import Path
from collections import Counter

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
FONT='Microsoft YaHei,Noto Sans CJK SC,Arial,sans-serif'
def esc(x):return html.escape(str(x),quote=True)
def text(x,y,s,size=13,color='#183149',other=''):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" {other}>{esc(s)}</text>'
def rect(x,y,w,h,fill,other=''):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" {other}/>'
def line(x,y,xx,yy,color='#dce5ec',other=''):
    return f'<line x1="{x}" y1="{y}" x2="{xx}" y2="{yy}" stroke="{color}" {other}/>'
def begin(w,h,title,subtitle):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(title)}">',f'<g font-family="{FONT}">',rect(0,0,w,h,'#f4f7fb'),text(34,43,title,24,'#122d46','font-weight="700"'),text(34,70,subtitle,13,'#526a80')]
def save(name,svg): (HERE/name).write_text('\n'.join(svg+['</g></svg>'])+'\n',encoding='utf-8')
def read(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write(name,fields,rows):
    with (HERE/name).open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(rows)
def number(s):
    if s in ('','NA','None'):return None
    v=float(s)
    if not math.isfinite(v):raise ValueError('nonfinite '+str(s))
    return v
def fmt(s,n=3):
    v=number(s);return 'NA' if v is None else f'{v:.{n}f}'
def integer(r,k):
    if r[k] in ('','NA'):raise ValueError(f'missing {k}: {r.get("case")}')
    return int(r[k])
def ratio(r,core=0):
    # Use original integer IPC denominator, never rounded displayed ratios.
    i=integer(r,f'cpu{core}_inst'); c=integer(r,f'cpu{core}_cycles')
    ui=integer(r,f'base_cpu{core}_inst');uc=integer(r,f'base_cpu{core}_cycles')
    if not c or not ui or not uc:raise ValueError('zero IPC denominator '+r['case'])
    return Fraction(i*uc,c*ui)
def select():
    summary=read(ROOT/'summary.csv');roles=read(ROOT/'roles.csv')
    bycase={}
    for r in summary:
        if r['case'] in bycase:raise ValueError('duplicate summary case '+r['case'])
        bycase[r['case']]=r
    expected={'B1':{(n,m) for n in (64,128,256,384,512) for m in ('cpu-only','fixed28','fixed36','fixed40','fixed42')},
              'B2':{(n,m) for n in (1024,768,512,256,0) for m in ('cpu-only','fixed40','one0','one1','alt')}}
    got={'B1':set(),'B2':set()};lookup={}
    for role in roles:
        g=role['group'];m=role['mode'];c=role['case'];layout=role['layout']
        if g not in got:raise ValueError('unexpected group '+g)
        if c not in bycase:raise ValueError('missing role case '+c)
        r=bycase[c]; b0=int(r['b0']);b1=int(r['b1'])
        if r['addr']!=layout or r['mode']!=m:raise ValueError(f'role mismatch {c}')
        if g=='B1' and b0!=b1:raise ValueError('B1 pages unequal '+c)
        if g=='B2' and b0+b1!=1024:raise ValueError('B2 pages must sum to 1024 '+c)
        k=(b0,m)
        if k in got[g]:raise ValueError('duplicate role '+str((g,k)))
        got[g].add(k);lookup[g,b0,m]=r
    for g in got:
        if got[g]!=expected[g]:raise ValueError(f'incomplete {g}: missing {sorted(expected[g]-got[g])}, unexpected {sorted(got[g]-expected[g])}')
    if len(roles)!=50 or len({x['case'] for x in roles})!=48:raise ValueError('role/unique count differs from 50/48')
    return lookup

def overlap_figure(data):
    s=begin(1280,730,'B-1：服务分布重合与每例保护结果','只看无门控固定档；每格为一个真实 40 ms 运行，按每侧页数和固定发出间隔排列。')
    pages=(64,128,256,384,512); modes=('fixed28','fixed36','fixed40','fixed42')
    for j,m in enumerate(modes):s.append(text(325+j*220,115,m.replace('fixed',''),16,'#284861','text-anchor="middle" font-weight="700"'))
    cells=[]
    for i,p in enumerate(pages):
        y=140+i*103;s.append(text(158,y+46,f'{p} / {p}',16,'#284861','text-anchor="middle" font-weight="700"'))
        for j,m in enumerate(modes):
            r=data['B1',p,m];x=220+j*220; passed=integer(r,'pass40'); low=integer(r,'low_slices'); total=integer(r,'tiles')
            s.append(rect(x,y,207,92,'#e4f3ec' if passed else '#fbe8e2','rx="8"'))
            s.append(text(x+10,y+22,'通过' if passed else '未通过',13,'#25835d' if passed else '#b44d3b','font-weight="700"'))
            s.append(text(x+197,y+22,f'低段 {low}/400',12,'#314e62','text-anchor="end"'))
            s.append(text(x+10,y+46,f'A0 {fmt(r["A0"])}    A {fmt(r["A"])}',13,'#203c53'))
            s.append(text(x+10,y+69,f'合计 {total:,} 块',13,'#203c53'))
            s.append(text(x+197,y+69,f'CPU0 {float(ratio(r)):.3f}',12,'#314e62','text-anchor="end"'))
            cells.append(dict(case=r['case'],b0=p,b1=p,mode=m,A0=r['A0'],A=r['A'],min_ipc=r['min_ipc'],cpu0_ratio=r['cpu0_ratio'],low_slices=low,npu0_tiles=r['npu0_tiles'],npu1_tiles=r['npu1_tiles'],tiles=total,pass40=passed))
    s += [text(158,119,'Bank0 / Bank1 页数',12,'#526a80','text-anchor="middle"'),text(34,694,'A0：CPU0 与两台 NPU 的服务分布点积均值；A：合格 CPU 的最大均值。重合不是行冲突的因果证据。',13,'#526a80')]
    save('b1_overlap.svg',s)
    write('b1_plot_data.csv',['case','b0','b1','mode','A0','A','min_ipc','cpu0_ratio','low_slices','npu0_tiles','npu1_tiles','tiles','pass40'],cells)

def direction_data(data):
    results=[]
    for p in (1024,768,512,256,0):
        fixed=data['B2',p,'fixed40']; r0=data['B2',p,'one0']; r1=data['B2',p,'one1']; alt=data['B2',p,'alt']
        c0=ratio(r0);c1=ratio(r1);l0=integer(r0,'low_slices');l1=integer(r1,'low_slices')
        cpu_winner='0' if c0>c1 else '1' if c1>c0 else 'tie'
        low_winner='0' if l0<l1 else '1' if l1<l0 else 'tie'
        n0=integer(r0,'npu0_requests')+integer(r0,'npu1_requests');n1=integer(r1,'npu0_requests')+integer(r1,'npu1_requests')
        flow='NA' if not min(n0,n1) else str(int(100*abs(n0-n1)>min(n0,n1)))
        choice=fixed['choice'];
        if choice not in ('0','1','a','NA'):raise ValueError('unexpected choice '+choice)
        def match(w):return 'NA' if choice not in ('0','1') else ('tie' if w=='tie' else str(int(choice==w)))
        results.append(dict(layout=fixed['addr'],b0=p,b1=integer(fixed,'b1'),fixed_case=fixed['case'],fixed_A0=fixed['A0'],fixed_A=fixed['A'],fixed_D0=fixed['D0'],choice=choice,
                            one0_case=r0['case'],one1_case=r1['case'],alt_case=alt['case'],cpu0_winner=cpu_winner,low_winner=low_winner,cpu_choice_match=match(cpu_winner),low_choice_match=match(low_winner),
                            one0_cpu0_ratio=repr(float(c0)),one1_cpu0_ratio=repr(float(c1)),one0_low=l0,one1_low=l1,one0_requests=n0,one1_requests=n1,request_difference_gt_1pct=flow))
    fields=['layout','b0','b1','fixed_case','fixed_A0','fixed_A','fixed_D0','choice','one0_case','one1_case','alt_case','cpu0_winner','low_winner','cpu_choice_match','low_choice_match','one0_cpu0_ratio','one1_cpu0_ratio','one0_low','one1_low','one0_requests','one1_requests','request_difference_gt_1pct']
    write('b2_comparison.csv',fields,results)
    return results

def direction_figure(data,comparison):
    s=begin(1480,670,'B-2：固定 40 的方向预判与实际单台限流','预判只取对应布局无门控 fixed40 的真实服务统计；实测优劣分 CPU0 IPC 与低段两种口径。')
    heads=[(105,'CPU0 Bank0 / 1'),(305,'fixed40 A0 / D0'),(503,'全核投票'),(682,'CPU0 实测较优'),(865,'低段实测较优'),(1070,'单限授权差'),(1295,'判断与混杂')]
    for x,t in heads:s.append(text(x,117,t,13,'#526a80','text-anchor="middle" font-weight="700"'))
    for i,r in enumerate(comparison):
        y=140+i*91;s.append(rect(24,y,1432,80,'#ffffff' if i%2==0 else '#edf3f7','rx="8"'))
        c=r['choice'];pred={'0':'挡 0','1':'挡 1','a':'轮换 / 弃权','NA':'缺测'}[c]
        winner={'0':'挡 0','1':'挡 1','tie':'平局'}
        s += [text(105,y+31,f'{r["b0"]} / {r["b1"]}',15,'#183149','text-anchor="middle"'),
              text(305,y+31,f'{fmt(r["fixed_A0"])} / {fmt(r["fixed_D0"])}',14,'#183149','text-anchor="middle"'),
              text(503,y+31,pred,14,'#3b637c','text-anchor="middle"'),
              text(682,y+31,winner[r['cpu0_winner']],14,'#183149','text-anchor="middle"'),
              text(682,y+55,f'{float(r["one0_cpu0_ratio"]):.4f} / {float(r["one1_cpu0_ratio"]):.4f}',11,'#678094','text-anchor="middle"'),
              text(865,y+31,winner[r['low_winner']],14,'#183149','text-anchor="middle"'),
              text(865,y+55,f'{r["one0_low"]} / {r["one1_low"]} 段',11,'#678094','text-anchor="middle"'),
              text(1070,y+31,f'{r["one0_requests"]:,} / {r["one1_requests"]:,}',12,'#183149','text-anchor="middle"')]
        mix=r['request_difference_gt_1pct'];s.append(text(1295,y+31,'授权差 >1%' if mix=='1' else ('授权差 ≤1%' if mix=='0' else '授权差 NA'),13,'#b34d37' if mix=='1' else '#287b62','text-anchor="middle"'))
        s.append(text(1295,y+55,f'IPC匹配 {r["cpu_choice_match"]}；低段匹配 {r["low_choice_match"]}',11,'#678094','text-anchor="middle"'))
    s.append(text(34,632,'choice 是全部合格核单方向投票；D0 仅为 CPU0 的差值。授权差阈值按两组总新请求的较小值计算，不等同于实际 DRAM 服务。',13,'#526a80'))
    save('b2_direction.svg',s)

def fairness_figure(data):
    s=begin(1340,810,'B-2：两台 NPU 独立进度与授权量','每行一项真实运行，固定40、单台暂停与交替暂停分开；块计数和授权计数不视为因果等量。')
    for j,mode in enumerate(('fixed40','one0','one1','alt')):
        s.append(text(350+j*260,115,{'fixed40':'无门控','one0':'暂停 0','one1':'暂停 1','alt':'交替暂停'}[mode],15,'#284861','text-anchor="middle" font-weight="700"'))
    rows=[]
    for i,p in enumerate((1024,768,512,256,0)):
        y=140+i*120;s.append(text(110,y+48,f'{p} / {1024-p}',15,'#284861','text-anchor="middle"'))
        for j,m in enumerate(('fixed40','one0','one1','alt')):
            r=data['B2',p,m];x=225+j*260;n0=integer(r,'npu0_tiles');n1=integer(r,'npu1_tiles');total=n0+n1
            check=integer(r,'tiles');
            if total!=check:raise ValueError('NPU tile sum mismatch '+r['case'])
            s.append(rect(x,y,245,104,'white','rx="8"'))
            s.append(text(x+10,y+22,f'{n0:,} / {n1:,} 块',13,'#263e56'))
            s.append(rect(x+10,y+33,225,10,'#e9eef2','rx="5"'))
            if total:s.append(rect(x+10,y+33,225*n0/total,10,'#458aa8','rx="5"'))
            s.append(text(x+10,y+63,f'总块 {total:,}；NPU0 占比 {n0/total:.1%}' if total else '总块 0；占比 NA',12,'#526a80'))
            s.append(text(x+10,y+84,f'授权 {integer(r,"npu0_requests"):,} / {integer(r,"npu1_requests"):,}',12,'#526a80'))
            rows.append(dict(case=r['case'],b0=p,b1=1024-p,mode=m,npu0_tiles=n0,npu1_tiles=n1,tiles=total,npu0_share=repr(n0/total) if total else 'NA',npu0_requests=r['npu0_requests'],npu1_requests=r['npu1_requests'],max_gap0_us=r['max_gap0_us'],max_gap1_us=r['max_gap1_us'],pass40=r['pass40']))
    s.append(text(34,767,'蓝条为 NPU0 完成块占比；配对吞吐收益只适用于两侧均通过整窗 CPU、视频和短段门槛的情况。',13,'#526a80'))
    save('b2_npu_progress.svg',s)
    write('b2_npu_plot_data.csv',['case','b0','b1','mode','npu0_tiles','npu1_tiles','tiles','npu0_share','npu0_requests','npu1_requests','max_gap0_us','max_gap1_us','pass40'],rows)

def main():
    data=select() # Fail before creating any result if roles are missing or inconsistent.
    overlap_figure(data);comparison=direction_data(data);direction_figure(data,comparison);fairness_figure(data)
    (HERE/'图注.md').write_text('''# 5.3B 图注及重现\n\n仅使用本批 `summary.csv` 与 `roles.csv`；运行 `python3 figures/make_figures.py`。输入不齐或组别不符立即报错，不以缺测当性能失败。B1 五种每侧页数 × 四种固定周期；B2 五种 Bank0/Bank1 页面分布 × 四种固定40或门控方案。共同引用的 512/512 两个角色不作为额外实跑。\n\n- `b1_overlap.svg`：展示每例 A0、A、低段和总完成量。A0 是 CPU0 与两台 NPU 实际服务分布点积的均值；A 是所有合格核的 Ai 最大值。保护为四核整窗 ≥90%、两路视频零损失以及低段 ≤40/400 的联合判定。仅按已测离散点展示，不推断连续边界；服务分布重合不是冲突因果证据。\n- `b2_direction.svg`：仅取同布局固定40的 A0、D0 和全合格核投票 choice 作离线预判。choice=0/1 分别建议限 0/1，a 为无单一方向；D0 仅是 CPU0 的 R0−R1，不能替代四核投票。实测单停优劣分别按 CPU0 整窗 IPC 精确整数比值和低段数判定，平局单列。授权差超过较小总数的 1% 单独标混杂，授权与 DRAM 实排不同。匹配 1/0 表示匹配/不匹配，tie 为实测平局、NA 为无方向预测。\n- `b2_npu_progress.svg`：每台设备完成块、合计、完成占比和各自新授权，保留每台最长间隔及通过标记于 `b2_npu_plot_data.csv`。不把方向匹配视作吞吐收益。仅当同输入比较两侧都满足联合判据才可讨论吞吐改善。\n\n原始小数和准确计数留在同目录 `*_data.csv` 与 `b2_comparison.csv`，图上四舍五入仅为显示；无未来信息、无在线策略实证或连续边界推论。\n''',encoding='utf-8')
    print('5.3B figures generated from 50 roles / 48 cases')
if __name__=='__main__':main()
