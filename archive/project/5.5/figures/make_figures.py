#!/usr/bin/env python3
"""SOC55 plots from recorded windows, actual transition events and summary."""
import csv, hashlib, json, math
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from svg_utils import SVG, Axis, steps, band, event

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
ROLES=('F40','F42','RR40','Once40','P40','PS40')
SCENARIOS=('C-B','C-H0','C-H1','M-B-H0','M-H0-B','M-B-H1','M-H1-B','H-B-H0','H-H0-B','T-B-H0','T-H0-B')
ROLE_SETS={**{k:('U','F40','P40') for k in SCENARIOS[:3]},
           **{k:('U','F40','F42','RR40','Once40','P40','PS40') for k in SCENARIOS[3:9]},
           **{k:('U','F40','Once40','P40','PS40') for k in SCENARIOS[9:]}}
PLOT_SCENARIOS=('M-B-H0','M-H0-B')
PLOT_ROLES=('Once40','P40')
THRESHOLD=Fraction(17,20)
def find(name):
    paths=[p for p in (ROOT/name,ROOT/'tables'/name) if p.is_file()]
    if len(paths)!=1:raise ValueError(f'expected one {name}, found {paths}')
    return paths[0]
def read(p):
    with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write(name,fields,rows):
    with (HERE/name).open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows({k:r[k] for k in fields} for r in rows)
def integer(r,k):
    x=r.get(k,'')
    if x in ('','NA','None'):raise ValueError(f'{r.get("case")}: missing {k}')
    return int(x)
def value(s):
    if s in ('','NA','None'):return None
    v=float(Fraction(s))
    if not math.isfinite(v):raise ValueError(f'nonfinite {s}')
    return v
def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def load():
    sp,tp,xp=map(find,('summary.csv','timeline.csv','transitions.csv'))
    summaries,timeline,transitions=map(read,(sp,tp,xp));roles={};cases={}
    for r in summaries:
        scenario,role,case=r['scenario'],r['role'],r['case']
        if scenario not in ROLE_SETS or role not in ROLE_SETS[scenario]:raise ValueError(f'unregistered {case}')
        if case!=f'{scenario}-{role}' or (scenario,role) in roles or case in cases:raise ValueError('duplicate or unexpected case '+case)
        roles[scenario,role]=r;cases[case]=r
        if role!='U' and (integer(r,'pass40') not in (0,1) or not 0<=integer(r,'low_slices')<=400):raise ValueError('bad pass or low '+case)
        if role!='U' and integer(r,'pass40') and integer(r,'low_slices')>40:raise ValueError('pass contradicts low '+case)
        if integer(r,'tiles')!=integer(r,'npu0_tiles')+integer(r,'npu1_tiles'):raise ValueError('tile accounting '+case)
    expected={(s,r) for s,rs in ROLE_SETS.items() for r in rs}
    if set(roles)!=expected:raise ValueError(f'role mismatch: missing {sorted(expected-set(roles))}, extra {sorted(set(roles)-expected)}')
    series=defaultdict(dict)
    for r in timeline:
        c=r['case'];j=integer(r,'j')
        if c not in cases or r['scenario']!=cases[c]['scenario'] or r['role']!=cases[c]['role']:raise ValueError('unknown timeline case '+c)
        if j in series[c] or not 1<=j<=400:raise ValueError('duplicate or bad timeline index '+c)
        if value(r['begin_us'])!=(j-1)*100 or value(r['end_us'])!=j*100:raise ValueError('bad ROI window '+c+' '+str(j))
        if integer(r,'c0_b0')<0 or integer(r,'c0_b1')<0 or integer(r,'c0_total')<integer(r,'c0_b0')+integer(r,'c0_b1'):raise ValueError('bad CPU bank counters '+c)
        if integer(r,'gate') not in (0,1) or integer(r,'slow') not in (0,1) or integer(r,'low') not in (0,1):raise ValueError('bad window flag '+c)
        if min(integer(r,k) for k in ('tiles0','tiles1','blocked'))<0:raise ValueError('negative window counter '+c)
        v=value(r['P'])
        if v is not None and not 0<=v<=1:raise ValueError('bad overlap P '+c)
        series[c][j]=r
    if set(series)!=set(cases):raise ValueError('timeline cases differ from summary')
    for c,r in cases.items():
        z=series[c]
        if set(z)!=set(range(1,401)):raise ValueError('missing timeline windows '+c)
        for field,actual in [('low_slices',sum(integer(x,'low') for x in z.values())),('npu0_tiles',sum(integer(x,'tiles0') for x in z.values())),('npu1_tiles',sum(integer(x,'tiles1') for x in z.values())),('gate_windows',sum(integer(x,'gate') for x in z.values())),('pulses',sum(integer(x,'slow') for x in z.values()))]:
            if integer(r,field)!=actual:raise ValueError('summary/timeline mismatch '+c+' '+field)
    events=defaultdict(list)
    for r in transitions:
        c=r['case']
        if c not in cases or r['scenario']!=cases[c]['scenario'] or r['role']!=cases[c]['role']:raise ValueError('unknown transition case '+c)
        for field in ('target_us','t0_us','t1_us','t2_us','t3_us','first_service_us'):
            v=value(r[field])
            if v is not None and not 0<=v<=40000:raise ValueError('transition outside ROI '+c+' '+field)
        events[c].append(r)
    return (sp,tp,xp),roles,series,events

def coverage(roles):
    svg=SVG(1650,1520,'5.5 场景覆盖：各方法真实保护与 NPU 进度','每格为一个独立 40 ms 实跑；灰色表示协议未计划，绿色通过、红色未通过。')
    for j,r in enumerate(ROLES):svg.text(280+j*220,118,r,15,'#31556b','text-anchor="middle" font-weight="700"')
    out=[]
    for i,s in enumerate(SCENARIOS):
        y=142+i*116;svg.text(110,y+40,s,14,'#2b4d63','text-anchor="middle" font-weight="700"')
        group='A 同类' if i<3 else 'B 主场景' if i<7 else 'C 压力' if i<9 else 'C 错位'
        svg.text(110,y+63,group,11,'#698192','text-anchor="middle"')
        for j,role in enumerate(ROLES):
            x=180+j*220;r=roles.get((s,role))
            if r is None:
                svg.rect(x,y,205,98,'#e9eef2','rx="7"');svg.text(x+102,y+53,'未计划',12,'#8697a4','text-anchor="middle"');continue
            ok=integer(r,'pass40');low=integer(r,'low_slices');a=integer(r,'npu0_tiles');b=integer(r,'npu1_tiles')
            svg.rect(x,y,205,98,'#e1f1e8' if ok else '#fae7e0','rx="7"')
            svg.text(x+10,y+21,'通过' if ok else '未通过',12,'#21815d' if ok else '#b34c39','font-weight="700"')
            svg.text(x+194,y+21,f'低段 {low}/400',11,'#536f80','text-anchor="end"')
            svg.text(x+10,y+48,f'NPU0 / 1  {a:,} / {b:,}',12)
            svg.text(x+10,y+73,f'合计 {a+b:,} 块',12)
            out.append({k:r[k] for k in ('case','scenario','role','low_slices','pass40','tiles','npu0_tiles','npu1_tiles','gate_windows','pulses')})
    svg.text(32,1450,'联合通过：四核全窗各 ≥90%、两路视频零损失、任一核低段 ≤40/400。失败保留；只在同场景双方通过时比较吞吐。',13,'#526b80')
    svg.text(32,1477,'各角色计划数量不同，灰色为未计划而非性能失败；不以通过子集均值替代总体覆盖。',13,'#526b80')
    svg.save(HERE/'scenario_coverage.svg')
    write('scenario_coverage_data.csv',['case','scenario','role','low_slices','pass40','tiles','npu0_tiles','npu1_tiles','gate_windows','pulses'],out)
    write('coverage_by_role.csv',['role','passed','planned'],[dict(role=r,passed=sum(integer(roles[s,r],'pass40') for s in SCENARIOS if (s,r) in roles),planned=sum((s,r) in roles for s in SCENARIOS)) for r in ROLES])

def timeplot(scenario,roles,series,events):
    svg=SVG(1570,1130,scenario+'：程序标记、服务与实际控制','每条方案单独使用本场景匹配 U；横轴是实际 ROI 时间，各窗为实测统计，不跨缺失值连线。')
    x0,x1=255,1485;axis=Axis(0,40000,x0,x1)
    exported=[]
    for n,role in enumerate(PLOT_ROLES):
        r=roles[scenario,role];case=r['case'];items=[series[case][j] for j in range(1,401)]; y=130+n*455
        svg.rect(20,y-28,1530,430,'white','rx="12"')
        svg.text(40,y,role+' · '+case,16,'#23475e','font-weight="700"')
        axes=[(y+38,y+98,'CPU0 已安排 bank 占比'),(y+114,y+164,'P：左端观测'),(y+180,y+192,'已执行门控'),(y+208,y+258,'最差核 IPC / U'),(y+274,y+324,'每窗 NPU 完成块')]
        for a,b,label in axes:svg.text(x0-14,a+12,label,11,'#5b7486','text-anchor="end"')
        for j in range(5):svg.line(x0+j*(x1-x0)/4,y+28,x0+j*(x1-x0)/4,y+324,'#e8eef2')
        def window(r,val):return (value(r['begin_us']),value(r['end_us']),val)
        for key,color in (('c0_b0','#2186a5'),('c0_b1','#a460aa')):
            rows=[window(z,(integer(z,key)/integer(z,'c0_total') if integer(z,'c0_total') else None)) for z in items]
            steps(svg,axis,rows,y+38,y+98,0,1,color)
        svg.text(x1,y+38,'Bank0 蓝 / Bank1 紫；分母包括所有 bank',11,'#648090','text-anchor="end"')
        pp=[window(z,value(z['P'])) for z in items];steps(svg,axis,pp,y+114,y+164,0,1,'#d07c42')
        yt=y+164-float(THRESHOLD)*50;svg.line(x0,yt,x1,yt,'#bd6650',1,'stroke-dasharray="5 4"')
        svg.text(x1,y+125,'P = 17/20 虚线',11,'#a85f46','text-anchor="end"')
        for z in items:
            if integer(z,'gate'):band(svg,axis,value(z['begin_us']),value(z['end_us']),y+180,12,'#498da7',f'动作窗 {z["j"]}: gate=1')
        ivals=[]
        for z in items:
            v=[value(z[f'ipc{i}']) for i in range(4)];ivals.append(None if any(k is None for k in v) else min(v))
        valid=[v for v in ivals if v is not None]
        ymax=max(1.0,math.ceil(max(valid,default=1)*10)/10)
        steps(svg,axis,[window(z,v) for z,v in zip(items,ivals)],y+208,y+258,0,ymax,'#608a59')
        y90=y+258-.9/ymax*50;svg.line(x0,y90,x1,y90,'#c36552',1,'stroke-dasharray="5 4"')
        svg.text(x1,y+217,f'虚线 0.90；轴上界 {ymax:g}',11,'#a85f46','text-anchor="end"')
        max_tiles=max((max(integer(z,'tiles0'),integer(z,'tiles1')) for z in items),default=0)
        if max_tiles:
            for z in items:
                a,b=axis.x(value(z['begin_us'])),axis.x(value(z['end_us']));w=(b-a)/2
                for k,col,off in [('tiles0','#377b9d',0),('tiles1','#d18a4d',w)]:
                    height=integer(z,k)*50/max_tiles;svg.rect(a+off,y+324-height,w,height,col)
        svg.text(x1,y+284,f'NPU0 蓝 / NPU1 橙；每台上界 {max_tiles} 块/窗',11,'#648090','text-anchor="end"')
        ev=events.get(case,[]);missing=0
        for row in ev:
            t0=value(row['t0_us'])
            if t0 is None:missing+=1;continue
            event(svg,axis,t0,y+28,y+324,'',color='#bd6650')
            svg.text(axis.x(t0)+3,y+348,'程序标记 '+row['event'],10,'#a85f46')
        if not ev or missing:svg.text(40,y+372,f'程序标记缺记录：{missing if ev else "全部"}',11,'#b2523c')
        axis.draw(svg,y+354,[(0,'0'),(10000,'10'),(20000,'20'),(30000,'30'),(40000,'40')],'实际 ROI 时间 / ms')
        for z in items:exported.append({k:z[k] for k in ('case','scenario','role','j','begin_us','end_us','c0_b0','c0_b1','c0_total','P','gate','period','slow','blocked','ipc0','ipc1','ipc2','ipc3','low','tiles0','tiles1')})
    svg.text(32,1090,'P 是动作窗左端用已结束五窗得到的观测；虚线 17/20 是严格开启阈值。竖虚线是真实 t0，不是目标时间。',13,'#526b80')
    svg.text(32,1115,'已安排突发不等于实际完成；CPU0 两 bank 曲线的分母包括其它 bank；无服务的窗留空。',13,'#526b80')
    svg.save(HERE/(scenario+'_timeline.svg'))
    write(scenario+'_timeline_data.csv',['case','scenario','role','j','begin_us','end_us','c0_b0','c0_b1','c0_total','P','gate','period','slow','blocked','ipc0','ipc1','ipc2','ipc3','low','tiles0','tiles1'],exported)

def zoom(roles,events):
    scenario='M-B-H0';selected=[]
    for role in PLOT_ROLES:
        case=roles[scenario,role]['case'];rows=[x for x in events.get(case,[]) if value(x['t0_us']) is not None]
        if not rows:raise ValueError('first actual transition missing for '+case)
        row=min(rows,key=lambda x:value(x['t0_us']));selected.append(row)
    left=max(0,min(value(x['t0_us']) for x in selected)-500)
    right=min(40000,max(value(x['t0_us']) for x in selected)+1500)
    if right<=left:raise ValueError('empty zoom domain')
    svg=SVG(1500,700,'首次真实换链：程序标记与控制响应放大','选取 M-B-H0 中 Once40、P40 各自最早有 t0 的事件；横轴为同一个真实 ROI 时间尺度。')
    axis=Axis(left,right,410,1430);fields=(('target_us','目标','#acb8c1'),('t0_us','t0 程序标记','#31566d'),('first_service_us','新链首次调度','#438e9b'),('t1_us','t1 控制决定','#d08a45'),('t2_us','t2 实际作用','#bc4c43'),('t3_us','t3 恢复','#6b985b'))
    for panel,r in enumerate(selected):
        y=140+panel*245;svg.rect(25,y-30,1450,210,'white','rx="12"')
        svg.text(48,y,f'{r["case"]}  ·  {r["from_state"]} → {r["to_state"]}  ·  事件 {r["event"]}',15,'#23475e','font-weight="700"')
        outside=[];missing=[]
        for j,(key,label,col) in enumerate(fields):
            yy=y+28+j*23;svg.text(330,yy+4,label,12,'#526d7c','text-anchor="end"');svg.line(410,yy,1430,yy,'#e1eaef')
            v=value(r[key])
            if v is None:missing.append(label);svg.text(420,yy+4,'未记录',11,'#a67a65');continue
            if left<=v<=right:
                x=axis.x(v);svg.circle(x,yy,5,col,f'{label} = {v:.10g} us');svg.text(x+8,yy+4,f'{v:.10g}',11,col)
            else:outside.append(label+' '+format(v,'g')+' μs')
        svg.text(48,y+180,'门控状态：'+r['gate_status']+'；恢复：'+r['recovery'],12,'#526b80')
        svg.text(48,y+198,'视野外：'+('、'.join(outside) if outside else '无'),11,'#7a8e9a')
    ticks=[(left+(right-left)*i/4,f'{(left+(right-left)*i/4)/1000:.3f}') for i in range(5)]
    axis.draw(svg,620,ticks,'实际 ROI 时间 / ms')
    svg.text(32,683,'空值为未记录，不推断发生或恢复；t1 是决定、t2 是实际作用，控制器已安排服务不是 DRAM 完成。',13,'#526b80')
    svg.save(HERE/'first_switch_zoom.svg')
    write('first_switch_zoom_data.csv',['case','scenario','role','event','from_state','to_state','target_us','t0_us','t1_us','t2_us','t3_us','gate_status','recovery','first_service_us'],selected)

def main():
    paths,roles,series,events=load()
    coverage(roles)
    for scenario in PLOT_SCENARIOS:timeplot(scenario,roles,series,events)
    zoom(roles,events)
    (HERE/'图注.md').write_text('''# 5.5 图注和复算入口\n\n`python3 -B figures/make_figures.py` 读取本批 `summary.csv`、`timeline.csv`、`transitions.csv`。先核验 11 场景、61 个实际角色、各自 400 个连续窗、逐窗 gate/低段/NPU 完成与汇总一致。缺角色或窗口立即报错。输入内容散列保存在 `figures_manifest.json`。\n\n- `scenario_coverage.svg` 给每个计划混跑的保护状态、低窗、两台及总完成数；灰色未计划不是未达标。保护为各核整窗 IPC ≥同场景 U 的90%、两路视频零损失、低窗≤40。单窗低是严格整数比较。仅同场景双方均通过时比较吞吐；该表不以成功子集作为总覆盖。\n- `M-B-H0_timeline.svg` 与 `M-H0-B_timeline.svg`：分别对实跑的 Once40/P40 绘制真实 ROI 时间、实际 CPU0 数据读在 Bank0/1 的已安排突发占全部 bank 的比例、动作窗左端 P、当窗已执行门控、该角色匹配 U 的最差核 IPC、每台 NPU 每窗块数。虚线 17/20 是 P 严格开启阈值；前五窗 P 空值不补。竖虚线只表示程序实际 t0，而不是目标时刻。低读数/IPC空窗不插值，比例分母零时留空。\n- `first_switch_zoom.svg` 对 M-B-H0 两个方法分别选最早实际 t0；用共同 ROI 横轴画目标、程序标记、新链首次控制器调度、决定、实际作用与恢复等记录。视野外列数值，空字段标未记录，不声称发生或恢复。新链调度不等于 DRAM 服务完成。两种方法的真实切换时刻可能不同。\n\n所有时刻是相对 ROI μs，400 个 `(左,右]` 100 μs 窗。实际程序链切换与控制边界按原始日志字段展示；P 为左端决策可用观测，门控字段为该动作窗的实际执行。两条曲线不能解释为可迁移因果收益，图上数值不替代整数判据或原始统计。\n''',encoding='utf-8')
    meta={'inputs':{str(p.relative_to(ROOT)):sha(p) for p in paths},'cases':len(roles),'windows':sum(map(len,series.values())),'plotted_scenarios':list(PLOT_SCENARIOS),'methods':list(PLOT_ROLES)}
    (HERE/'figures_manifest.json').write_text(json.dumps(meta,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(json.dumps(meta,ensure_ascii=False))
if __name__=='__main__':main()
