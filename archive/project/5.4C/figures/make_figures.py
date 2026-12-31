#!/usr/bin/env python3
"""5.4C per-layout coverage and recorded joint actions, Python stdlib only."""
import csv, hashlib, html, json
from collections import Counter
from fractions import Fraction
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
PAGES=(1024,768,512,256,0)
PRIMARY=('fixed42','fixed40','p40','s40','ps40','fixed39','p39','s39','ps39')
OFFLINE=('pm40','pm39')
MODES=PRIMARY+OFFLINE
LABEL={'fixed42':'固定42','fixed40':'固定40','p40':'P40','s40':'S40','ps40':'PS40','fixed39':'固定39','p39':'P39','s39':'S39','ps39':'PS39','pm40':'PM40','pm39':'PM39'}
FONT='Microsoft YaHei,Noto Sans CJK SC,Arial,sans-serif'
def esc(v):return html.escape(str(v),quote=True)
def text(x,y,s,size=13,color='#1b3348',extra=''):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" {extra}>{esc(s)}</text>'
def rect(x,y,w,h,fill,extra=''):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" {extra}/>'
def line(x,y,x2,y2,color='#d7e3eb',extra=''):
    return f'<line x1="{x}" y1="{y}" x2="{x2}" y2="{y2}" stroke="{color}" {extra}/>'
def begin(w,h,title,subtitle):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(title)}">',f'<g font-family="{FONT}">',rect(0,0,w,h,'#f4f7fb'),text(32,44,title,24,'#132e46','font-weight="700"'),text(32,72,subtitle,13,'#597184')]
def save(name,s):(HERE/name).write_text('\n'.join(s+['</g></svg>'])+'\n',encoding='utf-8')
def locate(name):
    paths=[p for p in (ROOT/name,ROOT/'tables'/name) if p.is_file()]
    if len(paths)!=1:raise ValueError(f'expected one {name}; found {paths}')
    return paths[0]
def read(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write(name,fields,rows):
    with (HERE/name).open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(rows)
def iv(row,k):
    s=row.get(k,'')
    if s in ('','NA','None'):raise ValueError(f'{row.get("case")}: missing {k}')
    return int(s)
def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def fraction_display(v):
    if v in ('','NA','None'):return 'NA'
    return str(Fraction(v))
def load():
    sp=locate('summary.csv');dp=locate('decisions.csv');summaries=read(sp);decisions=read(dp)
    role={};cases={}
    for r in summaries:
        p=iv(r,'b0');b1=iv(r,'b1');m=r['mode'];case=r['case']
        if m not in MODES+('cpu-only',):continue # separate diagnostic cases, if any
        if p not in PAGES or p+b1!=1024:raise ValueError(f'unexpected layout {case}')
        if (p,m) in role or case in cases:raise ValueError('duplicate role/case '+case)
        role[p,m]=r;cases[case]=r
    expected={(p,m) for p in PAGES for m in MODES+('cpu-only',)}
    if set(role)!=expected:raise ValueError(f'incomplete 60 roles; missing {sorted(expected-set(role))}, extra {sorted(set(role)-expected)}')
    for p in PAGES:
        baseline=role[p,'cpu-only']
        for m in MODES:
            r=role[p,m]
            if iv(r,'npu0_tiles')+iv(r,'npu1_tiles')!=iv(r,'tiles'):raise ValueError('tile accounting '+r['case'])
            if iv(r,'pass40') not in (0,1) or not 0<=iv(r,'low_slices')<=400:raise ValueError('bad pass or low count '+r['case'])
            if 'base_case' in r and r['base_case']!=baseline['case']:raise ValueError('incorrect paired baseline '+r['case'])
    traces={}
    for d in decisions:
        case=d['case']
        if case not in cases:continue
        slice_num=iv(d,'slice');series=traces.setdefault(case,{})
        if not 1<=slice_num<=400 or slice_num in series:raise ValueError('bad/duplicate slice '+case)
        if iv(d,'gate') not in (0,1) or iv(d,'pulse') not in (0,1) or iv(d,'low') not in (0,1):raise ValueError('bad decision flag '+case)
        for key in ('P','S'):
            if d[key] not in ('','NA','None'):Fraction(d[key])
        if any(iv(d,k)<0 for k in ('blocked','slots','grants','npu0','npu1')):raise ValueError('negative counter '+case)
        if iv(d,'npu0')+iv(d,'npu1')>iv(d,'grants') or iv(d,'grants')+iv(d,'blocked')>iv(d,'slots'):
            raise ValueError('per-slice grants inconsistent '+case)
        series[slice_num]=d
    # Each role has 400 actual interval records, including CPU-only and PM.
    if set(traces)!=set(cases):raise ValueError('decision/summary case sets differ')
    for case,r in cases.items():
        series=traces[case]
        if set(series)!=set(range(1,401)):raise ValueError('incomplete decision trace '+case)
        for key,actual in (('gate_windows',sum(iv(d,'gate') for d in series.values())),('pulses',sum(iv(d,'pulse') for d in series.values())),('low_slices',sum(iv(d,'low') for d in series.values()))):
            if iv(r,key)!=actual:raise ValueError('summary/trace '+key+' mismatch '+case)
        if 'npu0_requests' in r and sum(iv(d,'npu0') for d in series.values())!=iv(r,'npu0_requests'):raise ValueError('NPU0 grants mismatch '+case)
        if 'npu1_requests' in r and sum(iv(d,'npu1') for d in series.values())!=iv(r,'npu1_requests'):raise ValueError('NPU1 grants mismatch '+case)
    # Exact period and first-five-window checks for the two plotted PS cases.
    for p in (1024,512):
        r=role[p,'ps40'];series=traces.get(r['case'],{})
        if set(series)!=set(range(1,401)):raise ValueError('incomplete PS40 trace '+r['case'])
        if any(iv(series[i],'gate') or iv(series[i],'pulse') for i in range(1,6)):raise ValueError('warmup actions present '+r['case'])
        for i in range(1,401):
            d=series[i]
            if iv(d,'period')!=40+iv(d,'pulse'):raise ValueError('PS40 period/pulse mismatch '+r['case']+' '+str(i))
    return sp,dp,role,traces

def coverage(role):
    s=begin(2180,810,'5.4C：五布局联合保护与 NPU 实际进度','单格一项40 ms实跑。绿色为联合通过；PM 只作离线脉冲选时对照，P 门控仍在该运行中实时执行。')
    x0=170;cw=178
    for j,m in enumerate(MODES):
        x=x0+j*cw;s.append(text(x+81,116,LABEL[m],13,'#31566c','text-anchor="middle" font-weight="700"'))
        passed=sum(iv(role[p,m],'pass40') for p in PAGES)
        s.append(text(x+81,137,f'覆盖 {passed}/5',11,'#536e80','text-anchor="middle"'))
    s.append(rect(x0+9*cw-8,95,2,575,'#d49562'))
    records=[]
    for i,p in enumerate(PAGES):
        y=155+i*105;s.append(text(82,y+47,f'{p} / {1024-p}',14,'#31566c','text-anchor="middle" font-weight="700"'))
        for j,m in enumerate(MODES):
            r=role[p,m];x=x0+j*cw;passed=iv(r,'pass40');lo=iv(r,'low_slices');n0=iv(r,'npu0_tiles');n1=iv(r,'npu1_tiles')
            s += [rect(x,y,168,94,'#e2f2e9' if passed else '#fae6df','rx="8"'),
                  text(x+9,y+20,'通过' if passed else '未通过',12,'#21815d' if passed else '#b64e38','font-weight="700"'),
                  text(x+158,y+20,f'低 {lo}',11,'#526d7d','text-anchor="end"'),
                  text(x+9,y+46,f'{n0:,} / {n1:,}',12),text(x+9,y+70,f'合计 {n0+n1:,} 块',12)]
            records.append({k:r[k] for k in ('case','b0','b1','mode','low_slices','pass40','npu0_tiles','npu1_tiles','tiles')})
    s += [text(82,137,'Bank0 / 1 页',11,'#526d7d','text-anchor="middle"'),
          text(32,715,'块数按 NPU0 / NPU1；右侧 PM 列为对照而非部署策略。只在同布局双方均通过时比较吞吐。',13,'#526b80'),
          text(32,742,'联合通过：四核全窗各 ≥90%、两路视频零损失、400 窗中低段 ≤40。五布局全过才能谈整组约束下收益。',13,'#526b80')]
    save('layout_coverage.svg',s)
    write('layout_coverage_data.csv',['case','b0','b1','mode','low_slices','pass40','npu0_tiles','npu1_tiles','tiles'],records)
    write('method_coverage.csv',['mode','kind','passed_layouts','layouts'],[dict(mode=m,kind='offline_control' if m in OFFLINE else 'primary',passed_layouts=sum(iv(role[p,m],'pass40') for p in PAGES),layouts=5) for m in MODES])

def timeline(role,traces):
    s=begin(1840,1050,'PS40 的真实联合动作：极端与均衡布局','每格是一个 100 μs 动作窗；门控与单窗减速可同时发生。这里只展示已记录动作，不推断因果。')
    x0=310;scale=3.35;trace_rows=[];highlights=[]
    for panel,p in enumerate((1024,512)):
        r=role[p,'ps40'];series=traces[r['case']];y=136+panel*430
        s += [rect(25,y-29,1790,398,'white','rx="12"'),text(48,y,f'{r["case"]}   ·   CPU0 Bank0/1 页 {p}/{1024-p}',16,'#234960','font-weight="700"'),
              text(48,y+25,f'门控 {r["gate_windows"]}/400 窗  ·  减速脉冲 {r["pulses"]} 次  ·  低段 {r["low_slices"]}/400  ·  联合'+('通过' if iv(r,'pass40') else '未通过'),13,'#526b7d')]
        for xx,label in ((0,'0'),(100,'10'),(200,'20'),(300,'30'),(400,'40 ms')):
            x=x0+xx*scale;s.append(line(x,y+48,x,y+129,'#e0e8ee'));s.append(text(x,y+44,label,11,'#78909e','text-anchor="middle"'))
        for j,(field,label,col) in enumerate((('gate','P 门控','#438ca2'),('pulse','S 减速','#d27245'),('low','CPU 低段','#b84950'))):
            yy=y+57+j*23;s.append(text(x0-15,yy+9,label,12,'#425e71','text-anchor="end"'))
            s.append(rect(x0,yy,400*scale,11,'#edf2f5','rx="3"'))
            for i in range(1,401):
                if iv(series[i],field):s.append(rect(x0+(i-1)*scale,yy,scale+.05,11,col))
        both=[i for i in range(1,401) if iv(series[i],'gate') and iv(series[i],'pulse')]
        pulses=[i for i in range(1,401) if iv(series[i],'pulse')]
        gates=[i for i in range(1,401) if iv(series[i],'gate')]
        focus=(both or pulses or gates or [None])[0]
        kind='首次同时动作' if both else '无同时动作；首个减速' if pulses else '无减速；首个门控' if gates else '无门控与减速'
        s.append(text(48,y+160,kind+(f'：窗 {focus}' if focus is not None else ''),14,'#294b61','font-weight="700"'))
        headers=[(74,'动作窗'),(170,'门控'),(255,'减速'),(355,'周期'),(480,'P'),(600,'S'),(760,'原因'),(910,'被挡'),(1020,'机会'),(1135,'授权'),(1260,'NPU0'),(1375,'NPU1'),(1500,'低段')]
        for x,label in headers:s.append(text(x,y+187,label,11,'#718898','text-anchor="middle"'))
        if focus is not None:
            indices=range(max(1,focus-2),min(400,focus+2)+1)
            for j,i in enumerate(indices):
                d=series[i];yy=y+212+j*23
                if i==focus:s.append(rect(40,yy-15,1630,21,'#fff0df','rx="4"'))
                for x,k in [(74,'slice'),(170,'gate'),(255,'pulse'),(355,'period'),(480,'P'),(600,'S'),(760,'reason'),(910,'blocked'),(1020,'slots'),(1135,'grants'),(1260,'npu0'),(1375,'npu1'),(1500,'low')]:
                    value=fraction_display(d[k]) if k in ('P','S') else d[k]
                    s.append(text(x,yy,value,11,'#315267','text-anchor="middle"'))
                trace_rows.append({k:d[k] for k in ('case','slice','gate','pulse','period','P','S','reason','blocked','slots','grants','npu0','npu1','low')})
            highlights.append(dict(case=r['case'],focus_kind=kind,focus_slice=focus,simultaneous_windows=len(both),pulses=len(pulses),gated_windows=len(gates)))
        else:highlights.append(dict(case=r['case'],focus_kind=kind,focus_slice='',simultaneous_windows=0,pulses=0,gated_windows=0))
    s += [text(32,1010,'每色块仅表示该动作窗是否发生相应动作；授权不等于下游总线接收或 DRAM 完成。前5窗开放并计入评价。',13,'#526b80')]
    save('ps40_actions.svg',s)
    write('ps40_focus_windows.csv',['case','slice','gate','pulse','period','P','S','reason','blocked','slots','grants','npu0','npu1','low'],trace_rows)
    write('ps40_highlights.csv',['case','focus_kind','focus_slice','simultaneous_windows','pulses','gated_windows'],highlights)

def main():
    sp,dp,role,traces=load();coverage(role);timeline(role,traces)
    (HERE/'图注.md').write_text('''# 5.4C 图注与限制\n\n运行 `python3 -B figures/make_figures.py`。脚本读取本批 `summary.csv`、`decisions.csv`，核查 5 布局、60 个唯一角色（50 主角色含 5U，10 PM 对照）、设备完成计数和两个 PS40 400 窗的门控/脉冲/低段汇总。若运行尚未齐备、记录重复或核对不通过则报错，不将缺测画成失败。\n\n- `layout_coverage.svg` 展示九种主混跑及两种 PM：每格一布局，列头给五布局通过数，内容为低段和两台独立/合计完成。通过指逐核全窗≥90%、两视频零损失且低段≤40/400。PM 的脉冲时间离线制定，只用于对照；其 P 门控仍取该次运行的实时信息。只有同布局双方通过才可比较吞吐，五布局均过才可讨论整组约束下收益。\n- `ps40_actions.svg` 展示 1024/0 与 512/512 两个开发布局的真实逐窗 P 门控、S 减速和 CPU 低段。每色块是一个 (左,右] 的 100 μs 动作窗。优先放大首次门控与减速同时出现的窗，若没有则依次选首个减速、首个门控，且图中注明。表中 P、S 是前一决策时可见的原始精确分数；前5窗开放计分。获准不等于下游接收或 DRAM 服务完成。\n\n所有资料均为已登记的开发条件，不是独立留出；图只呈现实际观测，不把时序共现解释为因果收益，不对离散布局插值。完整准确值见同目录 CSV 与本批原始文件；未达标结果原样保留。\n''',encoding='utf-8')
    meta={'summary':str(sp.relative_to(ROOT)),'summary_sha256':sha(sp),'decisions':str(dp.relative_to(ROOT)),'decisions_sha256':sha(dp),'roles':len(role),'timeline_cases':[role[p,'ps40']['case'] for p in (1024,512)],'images':['layout_coverage.svg','ps40_actions.svg']}
    (HERE/'figures_manifest.json').write_text(json.dumps(meta,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(json.dumps(meta,ensure_ascii=False))
if __name__=='__main__':main()
