from pathlib import Path
from html import escape
import csv
d=Path(__file__).resolve().parent
def data(n):
    with (d/(n+'.csv')).open(encoding='utf-8-sig') as f:return list(csv.DictReader(f))
roles=['F40','P40','P12','Boost','Joint','Zero12','Zero20','Multi12']
groups=[('chain','指针读取与计算'),('phase','计算和读写交替'),('stream','连续读写'),('dual','两颗核同时竞争')]
A={x['input']:x for x in data('case') if x['group']!='heavy'}
X={v['input']:{s:tuple(map(int,v[s].split('|'))) for s in roles} for v in data('comparisons') if v['input'] in A}
def detail(i):
    r=A[i];t=r['program'];g=r['group'];pos={'H0':'Bank 0','H1':'Bank 1','SP':'分散'}[r['bank']]
    if g=='dual':
        labels={'I48':'指针 +48','I32':'指针 +32','V2':'跨两行读写'}
        return '核 0 '+labels[t]+' / 核 2 '+labels[r['cpu2_program']]
    if g=='phase':return ('先读写' if t.startswith('R') else '先计算')+' · 每段 '+t[1:]+' μs'
    if g=='stream':return '跨 '+t[1:]+' 条缓存行读写'
    return '链 '+t[0]+' · 每步加 '+t[1:]+' 条运算 · '+pos
def tag(i):
    x=X[i]
    if not x['Zero20'][0]:return 'fix'
    if x['Multi12'][2]!=x['Zero20'][2]:return 'cost'
    if x['Multi12'][1]==40:return 'edge'
    return 'phase' if A[i]['group']=='phase' else 'rest'
filters={'all':'全部输入','fix':'新增达标','cost':'原本达标但完成量减少','edge':'恰好达标','phase':'交替任务'}
html='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>5.7E · 逐组核对</title><style>
*{box-sizing:border-box}body{margin:0;background:#f5f7fa;color:#172e4c;font:16px/1.65 "Microsoft YaHei",sans-serif}main{max-width:1250px;margin:auto;padding:32px 24px}header{border-top:5px solid #990d24;padding-top:16px}h1{font-size:clamp(21px,3.4vw,34px);line-height:1.35;margin:8px 0}p{margin:7px 0}strong{color:#990d24}.note,footer{font-size:14px;color:#405879}input{position:absolute;opacity:0;width:1px;height:1px}label{display:inline-block;margin:10px 4px 0 0;border-radius:4px;padding:7px 13px;font-size:14px;border:1px solid #b7c6d9;background:white;cursor:pointer}input:checked+label{background:#193c64;color:white}input:focus-visible+label{outline:3px solid #e19532}
figure{margin:14px 0;max-height:66vh;overflow:auto;background:#fff;border:1px solid #c3d1e0}table{width:100%;min-width:1000px;text-align:center;border-spacing:0;font-variant-numeric:tabular-nums}
thead th{position:sticky;top:0;background:#193c64;color:white;z-index:2}thead th:nth-last-child(-n+2){background:#8b142b}thead small{font-weight:400;color:#efefef}
th,td{padding:8px 10px;border-bottom:1px solid #d4deea}th:first-child{text-align:left;font-size:14px;padding-left:14px}small{display:block;font-size:12px;color:#61758b}td{background:#edf6f3;color:#11574d}td:nth-child(2){background:white;color:#314e72}td small{color:inherit}td.bad{background:#fbe9ec;color:#92263c;font-weight:bold}td.bad small{font-weight:normal}tbody th{font-weight:500}.grouprow th{background:#dee8f3;color:#123460;font-weight:bold}tr.fix th:first-child{box-shadow:inset 4px 0 #0a7b65}tr.cost th:first-child{box-shadow:inset 4px 0 #b87310}tr.edge td:last-child{font-weight:bold;background:#fff2ce}details{margin-top:12px;font-size:15px}summary{font-weight:700;cursor:pointer}footer{margin:16px 0}
#fix:checked~figure tbody tr:not(.fix),#cost:checked~figure tbody tr:not(.cost),#edge:checked~figure tbody tr:not(.edge),#phase:checked~figure tbody tr:not(.phase){display:none}
@media(max-width:650px){main{padding:16px 10px}label{padding:5px 7px;font-size:13px}body{font-size:14px}figure{max-height:60vh}}
@media print{main{padding:0}figure{max-height:none;overflow:visible}input,label{display:none}table{min-width:0;font-size:12px}td,th{padding:3px}tr{break-inside:avoid}}
</style><main><header><div class="note">现代 SoC 芯片架构设计　/　5.7E 已知输入上的改进实验　/　2026.12.31</div>
<h1>Multi12 通过 32 组测试，4 组改变了限速方式</h1>
<p>对比最后两列。两组 75 Hz 双核测试从超限转为达标。相同程序在 90 Hz 下原本达标，加强保护后每组 NPU 完成量少了 21.90%。其余 28 组维持原结果。</p></header>
<p class="note">每格上行是 400 个时段中 CPU 性能未达标的时段数，<strong>超过 40 即超限</strong>。下行是两台 NPU 的完成块数。只在双方均达标的同一输入上比较完成量。</p>'''
for k,title in filters.items():
    n=sum(k=='all' or tag(i)==k for i in A)
    html+=f'<input type="radio" name="group" id="{k}" {"checked" if k=="all" else ""}><label for="{k}">{title} · {n}</label>'
html+='<figure><table><thead><tr><th>测试条件<small>全表共 32 组</small></th><th>帧率</th>'+''.join(f'<th>{m}<small>{sum(x[m][0] for x in X.values())}/32 达标</small></th>' for m in roles)+'</tr></thead><tbody>'
for g,name in groups:
    keys=[i for i in A if A[i]['group']==g]
    html+='<tr class="grouprow"><th>'+name+' · 达标组数</th><th></th>'+''.join(f'<th>{sum(X[k][m][0] for k in keys)}/{len(keys)}</th>' for m in roles)+'</tr>'
    for k in keys:
        html+=f'<tr class="{tag(k)}"><th>{escape(detail(k))}<small>{escape(k)}</small></th><td>{int(A[k]["hz"])} Hz</td>'
        for role in roles:
            valid,n,t=X[k][role]
            html+=f'<td class="{"ok" if valid else "bad"}">{n}{"" if valid else " 超"}<small>{t:,} 块</small></td>'
        html+='</tr>'
html+='''</tbody></table></figure>
<p class="note">最后一列为本轮新仿真，前七列为经核验的历史对照。全表通过数不随筛选变化。I 和 J 表示两种读取顺序，+48、+32 表示每步增加的整数运算数。</p>
<details open><summary>八种调度策略的区别</summary>
<p>各策略每隔 40 个时钟周期给设备一次共享发送机会。F40 不额外限速。CPU 和 NPU 访问高度重合时，P40 每 20 μs 暂停一台 NPU 发送新请求 4 μs，P12 暂停 12 μs，两台轮流。</p>
<p>Boost 在密集读写时加强至 12 μs。Joint 允许在判断需求较低时解除限制。Zero12 要求所有高度重合的核都有指令提交且最近一段的两项读计数均为零，才按低需求解除限速。Zero20 在此基础上将密集读写时的暂停时长提高到 20 μs，每段只暂停一台。</p><p><strong>Multi12</strong> 沿用 Zero20 的密集读写判断。如果没有任何一颗匹配核达到密集条件，但至少两颗匹配核仍有读取活动且在提交指令，则把普通的 4 μs 限速延长到 12 μs。</p></details>
<footer>按已知反例改进的开发实验。八次旧例回归不计入主表。全程平均 CPU 性能和视频传输全部达标。</footer></main></html>'''
(d/'5.7E逐组对照.html').write_text(html,encoding='utf8')

