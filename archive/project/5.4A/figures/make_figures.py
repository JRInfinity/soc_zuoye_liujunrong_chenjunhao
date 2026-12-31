#!/usr/bin/env python3
"""Render preregistered 5.4A results from summary.csv; no external packages."""
import csv, html, math
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
FONT='Microsoft YaHei,Noto Sans CJK SC,Arial,sans-serif'
PAGES=(1024,768,512,256,0)
MODES=('fixed40','fixed42','alt','arr','prr','pd','prr80','prr90')
LABEL={'fixed40':'固定40','fixed42':'固定42','alt':'轮换','arr':'A-RR','prr':'P-RR','pd':'P-D','prr80':'P-RR 0.80','prr90':'P-RR 0.90'}
def escape(x):return html.escape(str(x),quote=True)
def text(x,y,s,size=13,color='#1d3449',extra=''):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" {extra}>{escape(s)}</text>'
def rect(x,y,w,h,fill,extra=''):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" {extra}/>'
def begin(w,h,title,subtitle):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)}">',f'<g font-family="{FONT}">',rect(0,0,w,h,'#f4f7fa'),text(34,43,title,24,'#112b43','font-weight="700"'),text(34,70,subtitle,13,'#566e81')]
def save(name,parts):
    (HERE/name).write_text('\n'.join(parts+['</g></svg>'])+'\n',encoding='utf-8')
def read(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write(name,fields,rows):
    with (HERE/name).open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(rows)
def iv(row,k):
    v=row.get(k,'')
    if v in ('','NA','None'):raise ValueError(f'{row.get("case")}: missing {k}')
    return int(v)
def pct(v):
    if v in ('','NA','None'):return 'NA'
    x=float(v)
    if not math.isfinite(x):raise ValueError('nonfinite '+str(v))
    return f'{100*x:.2f}%'
def rows_by_role():
    rows=read(ROOT/'summary.csv'); byrole={}
    for r in rows:
        mode=r['mode']
        if mode not in MODES+('cpu-only',):continue # supplementary ablations are not duplicated
        if r['addr'].startswith('B') and '_' in r['addr']:
            a,b=r['addr'][1:].split('_',1);n=int(a);m=int(b)
        else: raise ValueError('unrecognised address '+r['addr'])
        if n not in PAGES or n+m!=1024:raise ValueError('unexpected layout '+r['addr'])
        k=(n,mode)
        if k in byrole:raise ValueError('duplicate role '+str(k))
        if r['case'] != f'e75{r["addr"]}-{mode}':raise ValueError('unexpected case '+r['case'])
        byrole[k]=r
    expected={(p,m) for p in PAGES for m in MODES+('cpu-only',)}
    if set(byrole)!=expected:raise ValueError(f'incomplete 45-role summary: missing {sorted(expected-set(byrole))}, extra {sorted(set(byrole)-expected)}')
    # Capture basic data integrity independently, without turning unavailable
    # experiment-specific statistics into invented zeroes.
    for p in PAGES:
        u=byrole[p,'cpu-only']
        for mode in MODES:
            r=byrole[p,mode]
            if r['base_case']!=u['case']:raise ValueError('wrong baseline '+r['case'])
            if iv(r,'segments')!=400:raise ValueError('wrong window '+r['case'])
            if iv(r,'npu0_tiles')+iv(r,'npu1_tiles')!=iv(r,'tiles'):raise ValueError('NPU completion accounting '+r['case'])
            for core in range(4):
                for typ in ('inst','cycles'):
                    if iv(r,f'base_cpu{core}_{typ}')!=iv(u,f'cpu{core}_{typ}'):
                        raise ValueError('CPU-only mismatch '+r['case'])
            # Independently recompute whole-window CPU and combined pass.
            cpu=all(10*iv(r,f'cpu{i}_inst')*iv(r,f'base_cpu{i}_cycles') >= 9*iv(r,f'base_cpu{i}_inst')*iv(r,f'cpu{i}_cycles') for i in range(4))
            passed=cpu and iv(r,'isp_loss')==0 and iv(r,'display_loss')==0 and iv(r,'low_slices')<=40
            if int(passed)!=iv(r,'pass40'):raise ValueError('pass mismatch '+r['case'])
            if mode in ('arr','prr','pd','prr80','prr90'):
                gate=iv(r,'gate_windows')
                if not 0<=gate<=400 or sum(iv(r,k) for k in ('only0','only1','rr'))!=gate:
                    raise ValueError('direction window accounting '+r['case'])
                if min(iv(r,k) for k in ('changes','only0','only1','rr','abstain'))<0:
                    raise ValueError('negative direction count '+r['case'])
    return byrole

def coverage(data):
    W=1560;s=begin(W,760,'5.4A：五种布局的约束通过与独立 NPU 进度','每格一个 40 ms 实测；绿色通过联合保护，红色未通过。块数是 NPU0 / NPU1，不将失败点视为吞吐收益。')
    x0=197; cw=164
    for j,m in enumerate(MODES):s.append(text(x0+j*cw+76,117,LABEL[m],13,'#31526a','text-anchor="middle" font-weight="700"'))
    records=[]
    for i,p in enumerate(PAGES):
        y=143+i*105;s.append(text(112,y+45,f'{p} / {1024-p}',15,'#31526a','text-anchor="middle" font-weight="700"'))
        for j,m in enumerate(MODES):
            r=data[p,m];x=x0+j*cw;passed=iv(r,'pass40');low=iv(r,'low_slices');n0=iv(r,'npu0_tiles');n1=iv(r,'npu1_tiles')
            s.append(rect(x,y,156,94,'#e0f1e9' if passed else '#f9e5df','rx="8"'))
            s.append(text(x+9,y+20,'通过' if passed else '未通过',12,'#21815d' if passed else '#b64d37','font-weight="700"'))
            s.append(text(x+148,y+20,f'{low}/400',11,'#47647a','text-anchor="end"'))
            s.append(text(x+9,y+44,f'{n0:,} / {n1:,}',12,'#1d3449'))
            s.append(text(x+9,y+66,f'总 {n0+n1:,} 块',12,'#1d3449'))
            s.append(text(x+148,y+84,pct(r['min_ipc']),11,'#526e82','text-anchor="end"'))
            records.append(dict(case=r['case'],addr=r['addr'],mode=m,min_ipc=r['min_ipc'],low_slices=low,npu0_tiles=n0,npu1_tiles=n1,tiles=n0+n1,max_gap0_us=r['max_gap0_us'],max_gap1_us=r['max_gap1_us'],isp_loss=r['isp_loss'],display_loss=r['display_loss'],pass40=passed))
    s += [text(112,120,'CPU0 Bank0 / 1 页',12,'#526a80','text-anchor="middle"'),text(34,716,'格内右上为低段数；右下为最差核全窗 IPC 保留率。联合通过：逐核 ≥90%、两路视频零损失、低段 ≤40/400。',13,'#526a80')]
    save('coverage_progress.svg',s)
    write('coverage_progress_data.csv',['case','addr','mode','min_ipc','low_slices','npu0_tiles','npu1_tiles','tiles','max_gap0_us','max_gap1_us','isp_loss','display_loss','pass40'],records)

def directions(data):
    modes=('arr','prr','pd','prr80','prr90');h=162+len(PAGES)*len(modes)*29+60
    s=begin(1420,h,'反馈门控：窗口覆盖、改变次数与方向计数','每行一项真实运行；A/P 仅从本次过去的服务计数得到，前 500 μs 反馈门控关闭且纳入评价。')
    x={'layout':90,'mode':230,'bar':330,'gate':620,'changes':755,'only0':875,'only1':980,'rr':1085,'abstain':1220,'pass':1340}
    for k,label in [('layout','Bank0 / 1'),('mode','方案'),('bar','门控窗 / 400'),('changes','改变'),('only0','仅挡0'),('only1','仅挡1'),('rr','轮换'),('abstain','弃权'),('pass','联合判定')]:
        s.append(text(x[k],117,label,12,'#526a80','text-anchor="middle" font-weight="700"'))
    records=[]
    for n,p in enumerate(PAGES):
        for j,m in enumerate(modes):
            r=data[p,m];y=142+(n*len(modes)+j)*29
            if j==0:s.append(rect(22,y-14,1376,29*len(modes),'white' if n%2==0 else '#edf3f7','rx="6"'))
            gate=iv(r,'gate_windows');changes=iv(r,'changes');passed=iv(r,'pass40')
            if not 0<=gate<=400:raise ValueError('gate windows outside range '+r['case'])
            values=[iv(r,k) for k in ('only0','only1','rr','abstain')]
            s.append(text(x['layout'],y+4,f'{p} / {1024-p}' if j==0 else '',12,'#31526a','text-anchor="middle"'))
            s.append(text(x['mode'],y+4,LABEL[m],12,'#31526a','text-anchor="middle"'))
            s.append(rect(330,y-7,240,10,'#dce7ed','rx="5"'))
            s.append(rect(330,y-7,240*gate/400,10,'#4f96aa','rx="5"'))
            for k,v in [('gate',gate),('changes',changes),('only0',values[0]),('only1',values[1]),('rr',values[2]),('abstain',values[3])]:s.append(text(x[k],y+4,str(v),12,'#31526a','text-anchor="middle"'))
            s.append(text(x['pass'],y+4,'通过' if passed else '未通过',12,'#21815d' if passed else '#b64d37','text-anchor="middle"'))
            records.append({k:r[k] for k in ('case','addr','mode','gate_windows','changes','only0','only1','rr','abstain','pass40')})
    s.append(text(34,h-22,'仅挡0、仅挡1和轮换是执行窗口数，合计为门控窗；弃权是反馈投票次数，含关闭期。改变包含首次开启。',12,'#526a80'))
    save('gate_directions.svg',s)
    write('gate_directions_data.csv',['case','addr','mode','gate_windows','changes','only0','only1','rr','abstain','pass40'],records)

def sensitivity(data):
    modes=('prr80','prr','prr90');headers=('P > 0.80','P > 0.85','P > 0.90')
    s=begin(1200,735,'预登记敏感性：P 门槛与实测结果','同一五个布局分别独立运行；开发点用于观察敏感性，不据此挑选最优阈值。')
    for j,h in enumerate(headers):s.append(text(345+j*268,115,h,15,'#31526a','text-anchor="middle" font-weight="700"'))
    records=[]
    for i,p in enumerate(PAGES):
        y=142+i*103;s.append(text(105,y+43,f'{p} / {1024-p}',15,'#31526a','text-anchor="middle"'))
        for j,m in enumerate(modes):
            r=data[p,m];x=221+j*268;passed=iv(r,'pass40');g=iv(r,'gate_windows');n0=iv(r,'npu0_tiles');n1=iv(r,'npu1_tiles')
            s.append(rect(x,y,248,94,'#e0f1e9' if passed else '#f9e5df','rx="8"'))
            s += [text(x+10,y+21,'通过' if passed else '未通过',12,'#21815d' if passed else '#b64d37','font-weight="700"'),text(x+238,y+21,f'门控 {g}/400 窗',12,'#31526a','text-anchor="end"'),
                  text(x+10,y+46,f'低段 {iv(r,"low_slices")} / 400',12,'#31526a'),text(x+10,y+70,f'完成 {n0:,} / {n1:,} 块',12,'#31526a')]
            records.append(dict(case=r['case'],addr=r['addr'],mode=m,gate_windows=g,low_slices=r['low_slices'],npu0_tiles=n0,npu1_tiles=n1,tiles=n0+n1,pass40=passed))
    s.append(text(34,700,'阈值比较没有独立留出，不表示推广能力；整窗保护和短段要求均按冻结门槛。',13,'#526a80'))
    save('threshold_sensitivity.svg',s)
    write('threshold_sensitivity_data.csv',['case','addr','mode','gate_windows','low_slices','npu0_tiles','npu1_tiles','tiles','pass40'],records)

def main():
    data=rows_by_role() # validation precedes all output
    coverage(data);directions(data);sensitivity(data)
    (HERE/'图注.md').write_text('''# 5.4A 图表与口径\n\n运行 `python3 figures/make_figures.py`。读取本批 `summary.csv`，检查五种布局、45 个预登记角色及各自 CPU-only 分母、四核整窗整数判据和设备完成量，失败时拒绝作图。每个角色的窗口是 40 ms，共 400 个 100 μs `(左,右]` 窗；不足或重复不是性能失败。\n\n- `coverage_progress.svg` 展示 40 个混跑的联合通过与每台完成块。联合门槛是四核各 ≥90%、两路视频零损失且低段 ≤40；失败点保留，不将失败点的块数作为可行吞吐收益。格内最差核比值仅显示四舍五入值。\n- `gate_directions.svg` 使用 `gate_windows`、`changes`、`only0`、`only1`、`rr`、`abstain` 原字段。gate_windows 是有门控的 100 μs 窗数，changes 为开关变化次数且包含首次开启；only0、only1、rr 是实际执行相应动作的窗口数，三项和等于 gate_windows；abstain 是反馈方向投票弃权次数，包含关闭期，不与窗口数相加。前 500 μs 反馈组全开并计入评价；控制只来自本次已经完成的服务。\n- `threshold_sensitivity.svg` 是预登记的 P>0.80、P>0.85、P>0.90 开发点，三组独立运行，不是留出验证或重新选阈值。\n\n蓝绿/红色只表示联合判定，不构成因果或连续边界推断。跨策略吞吐只有在同布局双方均通过时比较；各设备最长无完成时间、视频错误与原始值保存在对应 CSV 和原始 summary。图上的行间排列并不插值。\n''',encoding='utf-8')
    print('5.4A figures generated: 45 roles, 40 mixed runs')
if __name__=='__main__':main()
