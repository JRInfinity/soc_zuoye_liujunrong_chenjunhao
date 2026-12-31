#!/usr/bin/env python3
"""5.3A plotting: consumes frozen windows.csv, creates SVG and audit tables only."""
import csv, html, math
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / 'tables' / 'windows.csv'
FONT = 'Microsoft YaHei,Noto Sans CJK SC,Arial,sans-serif'

def esc(v): return html.escape(str(v), quote=True)
def text(x,y,s,size=13,fill='#18273a',extra=''):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" {extra}>{esc(s)}</text>'
def line(x1,y1,x2,y2,color='#dce4eb',width=1,extra=''):
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{width}" {extra}/>'
def rect(x,y,w,h,fill,extra=''):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" {extra}/>'
def begin(w,h,title):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(title)}">',
            f'<g font-family="{FONT}">',rect(0,0,w,h,'#f5f8fb'), text(36,43,title,24,'#10253e','font-weight="700"')]
def save(name,parts):
    (HERE/name).write_text('\n'.join(parts+['</g></svg>'])+'\n',encoding='utf-8')
def num(value):
    if value in ('','NA','None'): return None
    n=float(value)
    if not math.isfinite(n): raise ValueError(f'non-finite {value}')
    return n
def write_csv(name,fields,rows):
    with (HERE/name).open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fields,lineterminator='\n');w.writeheader();w.writerows(rows)

def scatter(rows):
    out=begin(1350,850,'四核等待信号与同窗 IPC 保留率')
    out.append(text(36,73,'每点为同核 100 μs 窗；仅目标数 ≥32。点重叠按网格聚合，面积表示窗数。',14,'#52677b'))
    out.append(text(36,96,'横轴为同批入账等待 / 校准等待（对数）；纵轴为该核相对配对 CPU-only 的 IPC。此图是同窗描述，不是下一窗预测。',13,'#52677b'))
    positions=[(70,150),(700,150),(70,475),(700,475)]; boxw=560; boxh=240
    xmin=math.log10(.05); xmax=math.log10(100); ymin=0; ymax=1.5
    def px(x): return max(0,min(1,(math.log10(max(.05,x))-xmin)/(xmax-xmin)))*boxw
    def py(y): return boxh-max(0,min(1,(y-ymin)/(ymax-ymin)))*boxh
    colors=['#1767a0','#d46738','#39976a','#9557a8']
    for i,(ox,oy) in enumerate(positions):
        out += [rect(ox-30,oy-40,610,300,'white','rx="12"'),text(ox,oy-16,f'CPU {i}',17,colors[i],'font-weight="700"')]
        for y in (0,.5,.9,1,1.5):
            yy=oy+py(y); out += [line(ox,yy,ox+boxw,yy,'#d97362' if y==.9 else '#e5ebf0',1,'stroke-dasharray="5 4"' if y==.9 else ''),text(ox-8,yy+4,f'{y:g}',11,'#748398','text-anchor="end"')]
        for x in (.1,1,1.12,10,100):
            xx=ox+px(x);out += [line(xx,oy,xx,oy+boxh,'#d97362' if x==1.12 else '#edf1f5',1,'stroke-dasharray="5 4"' if x==1.12 else ''),text(xx,oy+boxh+18,f'{x:g}',11,'#748398','text-anchor="middle"')]
        bins=Counter(); clipping=eligible=zero=0
        for row in rows:
            score=num(row[f'cpu{i}_score']); ratio=num(row[f'cpu{i}_ratio']); targets=int(row[f'cpu{i}_targets'])
            if score is None or ratio is None or targets<32: continue
            if score<=0:
                zero+=1
                continue
            eligible+=1;clipping+=int(score<.05 or score>100 or ratio<ymin or ratio>ymax)
            bins[(round(px(score)/4),round(py(ratio)/4))]+=1
        for (bx,by),n in bins.items():
            out.append(f'<circle cx="{ox+bx*4}" cy="{oy+by*4}" r="{min(6,1.3+math.log2(n+1)*.7):.2f}" fill="{colors[i]}" fill-opacity=".58"><title>{n} 个窗口</title></circle>')
        out.append(text(ox+boxw,oy-16,f'绘制 {eligible}；截断 {clipping}；非正 {zero}',12,'#52677b','text-anchor="end"'))
    out.append(text(675,825,'虚线：S=1.12 与 IPC=0.90；图中边界截断仅为显示，原始数值不变。',13,'#52677b','text-anchor="middle"'))
    save('per_core_scatter.svg',out)

def risk(rows):
    groups=defaultdict(lambda:[0,0,0,0,0,0])
    for r in rows:
        if int(r['idx'])>=400 or r['next_y']=='NA': continue
        g=groups[r['input']];g[4]+=1
        if num(r['score']) is None: continue
        g[0]+=1; g[1]+=int(r['next_y']);
        if int(r['alarm']):g[2]+=1;g[3]+=int(r['next_y'])
        g[5]+=1
    ordered=sorted(groups); h=max(310,170+len(ordered)*45)
    out=begin(1110,h,'告警后下一窗风险：逐输入对照')
    out.append(text(36,72,'同一可用信号窗口：深色为告警后风险，浅色为无条件风险；均以该输入全部固定档汇总。',14,'#52677b'))
    out.append(text(36,94,'没有告警时不绘制深色条；相邻窗口相关，图中不作为独立样本推断。',13,'#52677b'))
    x0=260; width=580; legend=[]
    for j,k in enumerate(ordered):
        eligible,events,alarms,after,alln,_=groups[k]; y=135+j*45
        out.append(text(x0-14,y+15,k,13,'#18273a','text-anchor="end"'))
        if eligible:
            out += [rect(x0,y,width*events/eligible,10,'#9bc9de','rx="4"'),text(x0+width+15,y+9,f'基率 {events}/{eligible} = {100*events/eligible:.1f}%',12)]
        if alarms:
            out += [rect(x0,y+14,width*after/alarms,10,'#d77748','rx="4"'),text(x0+width+15,y+23,f'告警 {after}/{alarms} = {100*after/alarms:.1f}%',12)]
        else: out.append(text(x0+width+15,y+23,'告警风险 NA（无告警）',12))
        legend.append(dict(input=k,all_predictable=alln,eligible=eligible,next_low=events,alarms=alarms,alarm_next_low=after,
                           base_risk=repr(events/eligible) if eligible else 'NA',alarm_risk=repr(after/alarms) if alarms else 'NA'))
    for tick in (0,.25,.5,.75,1):
        xx=x0+width*tick;out.extend([line(xx,120,xx,130+len(ordered)*45,'#e3eaf0'),text(xx,119,f'{tick:.0%}',11,'#6a7e91','text-anchor="middle"')])
    save('input_risk.svg',out)
    write_csv('input_risk_counts.csv',['input','all_predictable','eligible','next_low','alarms','alarm_next_low','base_risk','alarm_risk'],legend)

def examples(rows):
    cases=defaultdict(dict)
    for r in rows:
        i=int(r['idx']); check = i not in cases[r['case']]
        if not check: raise ValueError(f'duplicate row {r["case"]} {i}')
        cases[r['case']][i]=r
    candidates={'first_entry_miss':[],'false_alarm_no_low':[]}
    for r in rows:
        if int(r['idx'])>=400 or r['next_y']=='NA' or num(r['score']) is None: continue
        y=int(r['y']); next_y=int(r['next_y']); alarm=int(r['alarm'])
        if y==0 and next_y==1 and alarm==0:candidates['first_entry_miss'].append(r)
        if y==0 and next_y==0 and alarm==1:candidates['false_alarm_no_low'].append(r)
    chosen=[]
    for kind,c in candidates.items():
        # No global physical chronology exists across cases: use earliest ROI
        # slice, breaking ties by case name, and disclose this explicitly.
        if c:
            r=min(c,key=lambda x:(int(x['idx']),x['case']))
            chosen.append((kind,r))
    fields=['type','case','input','idx','y','next_y','score','leader','alarm','selection']
    write_csv('misclassification_events.csv',fields,[dict(type=k,**{x:r[x] for x in fields[1:-1]},selection='earliest_roi_idx_then_case') for k,r in chosen])
    w=1250; panel=300; h=130+panel*max(1,len(chosen));out=begin(w,h,'典型误判：真实窗口时间线')
    out.append(text(36,72,'每类取 ROI 内最早窗口，同窗号按 case 字典序；阴影为预测目标窗，不跨实验。',14,'#52677b'))
    for j,(kind,r) in enumerate(chosen):
        ox=120; oy=140+j*panel; idx=int(r['idx']); series=cases[r['case']]
        ids=[i for i in range(max(1,idx-5),min(400,idx+6)+1) if i in series]; step=86
        label='首次进入漏报：当前正常，下一窗低，未告警' if kind=='first_entry_miss' else '误报：当前与下一窗均正常，但告警'
        out += [rect(25,oy-36,1200,278,'white','rx="12"'),text(42,oy-12,f'{label}   {r["case"]}  ·  k={idx}',15,'#183049','font-weight="700"')]
        for q,n in enumerate(ids):
            x=ox+q*step; z=series[n]
            if n==idx+1:out.append(rect(x-30,oy+4,60,195,'#fff0dc','rx="5"'))
            out.append(text(x,oy+23,str(n),11,'#566d82','text-anchor="middle"'))
            out.append(text(x,oy+48,'低' if int(z['y']) else '正常',12,'#c14b36' if int(z['y']) else '#41846b','text-anchor="middle"'))
            out.append(text(x,oy+70,'告警' if int(z['alarm']) else '—',12,'#c14b36' if int(z['alarm']) else '#a1adba','text-anchor="middle"'))
            val=num(z['score']); out.append(text(x,oy+92,'NA' if val is None else f'{val:.3g}',12,'#253b55','text-anchor="middle"'))
            for i in range(4):
                val=num(z[f'cpu{i}_ratio']); label='NA' if val is None else f'{val:.3f}'
                out.append(text(x,oy+118+i*20,label,11,'#c14b36' if val is not None and val<.9 else '#486275','text-anchor="middle"'))
        for y,s in [(23,'窗号'),(48,'Y'),(70,'告警'),(92,'S'),(118,'CPU0'),(138,'CPU1'),(158,'CPU2'),(178,'CPU3')]:out.append(text(78,oy+y,s,11,'#718398','text-anchor="end"'))
        out.append(text(42,oy+223,'CPU 行显示各核同窗 IPC 保留率；告警在 k 窗末由 S > 1.12 判定，预测 k+1。',12,'#718398'))
    if not chosen: out.append(text(42,160,'未找到符合冻结定义且信号可用的样本。',15))
    save('misclassification_timeline.svg',out)

def main():
    with SOURCE.open(encoding='utf-8-sig',newline='') as f: rows=list(csv.DictReader(f))
    if not rows: raise ValueError('windows.csv empty')
    required={'case','input','idx','y','next_y','score','alarm'}|{f'cpu{i}_{k}' for i in range(4) for k in ('targets','ratio','score')}
    missing=required-set(rows[0]);
    if missing: raise ValueError(f'missing columns: {sorted(missing)}')
    bycase=defaultdict(dict)
    for r in rows:
        i=int(r['idx']); case=r['case']
        if i in bycase[case]: raise ValueError(f'duplicate {case} {i}')
        bycase[case][i]=r
        mask=0
        for core in range(4):
            a=int(r[f'cpu{core}_inst']); b=int(r[f'cpu{core}_cycles'])
            u=int(r[f'u_cpu{core}_inst']); v=int(r[f'u_cpu{core}_cycles'])
            if not b or not v or not u: raise ValueError(f'invalid IPC denominator {case} {i} core{core}')
            if 10*a*v < 9*u*b: mask |= 1<<core
        if mask!=int(r['mask']) or int(r['y'])!=int(mask!=0): raise ValueError(f'low mask mismatch {case} {i}')
        if r['score_num']!='NA':
            expected=int(25*int(r['score_num']) > 28*int(r['score_den']))
            if expected!=int(r['alarm']): raise ValueError(f'alarm mismatch {case} {i}')
    for case,case_rows in bycase.items():
        if set(case_rows)!=set(range(1,401)): raise ValueError(f'missing segment in {case}')
        for i in range(1,400):
            if int(case_rows[i]['next_y'])!=int(case_rows[i+1]['y']): raise ValueError(f'next label mismatch {case} {i}')
        if case_rows[400]['next_y']!='NA': raise ValueError(f'last next_y must be NA {case}')
    cohorts=Counter((r['hz'],r['cohort']) for r in rows)
    write_csv('sample_scope.csv',['hz','cohort','windows','cases'],[
        dict(hz=hz,cohort=cohort,windows=n,cases=len({r['case'] for r in rows if r['hz']==hz and r['cohort']==cohort}))
        for (hz,cohort),n in sorted(cohorts.items())])
    scatter(rows);risk(rows);examples(rows)
    scope='；'.join(f'{hz} Hz {cohort}：{n} 窗' for (hz,cohort),n in sorted(cohorts.items()))
    (HERE/'图注.md').write_text('''# 5.3A 图注与限制\n\n样本覆盖：'''+scope+'''。只包含输入表中的固定间隔混跑；不同频率在逐输入风险图按输入分开，未进行跨频汇总。`sample_scope.csv` 保留每层运行数与窗数。\n\n- `per_core_scatter.svg`：四核各自同窗的等待信号与 IPC 保留率，合并上列各频率和固定档；每点代表一个网格内的多个窗口，点大小表达数量；仅目标数 ≥32 的非空值。对数横轴不绘非正值并在图上报告其数目；坐标轴端点外的数值仅在图上截断，原表不改。图上每核保留窗口及截断数量。\n- `input_risk.svg`：相同输入全部固定档、仅可用信号的前399窗，浅色为下一窗低段基率，深色为告警后的下一窗低段频率。`input_risk_counts.csv` 留原始整数分子及分母；无告警记 NA。分组混合不同固定档，不作因果或独立样本推断。\n- `misclassification_timeline.svg`：冻结定义下的首次进入漏报和未低转未低误报，按 ROI 内最早窗选择，窗号相同时按 case 字典序决定；不同运行没有共同物理时间。完整事件见 `misclassification_events.csv`；阴影为下一窗。\n\n生成：在本目录执行 `python3 make_figures.py`；输入为 `../tables/windows.csv`。脚本独立用整数复核全部低段掩码、主告警和同 run 的下一窗标签；图中四舍五入数不能用于重算阈值。\n''',encoding='utf-8')
    print(f'{len(rows)} input rows; figures written to {HERE}')
if __name__=='__main__':main()
