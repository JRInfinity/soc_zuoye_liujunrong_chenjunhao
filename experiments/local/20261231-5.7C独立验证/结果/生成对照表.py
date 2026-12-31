"""从已核对的 CSV 生成独立 HTML。"""
from pathlib import Path
from html import escape as h
import csv
d=Path(__file__).resolve().parent
def rows(k):
    with (d/(k+'.csv')).open(encoding='utf-8-sig') as f:return list(csv.DictReader(f))
A={x['input']:x for x in rows('inputs')};S={x['case']:x for x in rows('summary')}
roles=['F40','P40','P12','Boost','Joint']
def val(k,r):return S[k+'-'+r]
def ok(k,r):return val(k,r)['pass40']=='1'
def tiles(k,r):return sum(int(val(k,r)[c]) for c in ('tiles0','tiles1'))
def label(x):
    p=x['program'];g=x['group']
    if g=='chain':
        a=('链 '+p[:1]+' · 每步增加 '+x['cpu0_ops']+' 条运算')
        return a+' · '+{'H0':'Bank 0','H1':'Bank 1','SP':'分散'}[x['bank']]
    if g=='stream':return '连续读写 · 跨 '+x['cpu0_line_stride']+' 条缓存行'
    if g=='phase':return '先'+('计算' if x['cpu0_initial']=='compute' else '读写')+' · 每段 '+x['cpu0_stage_us']+' μs'
    name={'I48':'指针 +48','I32':'指针 +32','V2':'跨 2 行读写'}
    return '核 0 '+name[p]+' / 核 2 '+name[x['cpu2_program']]
def cat(k):
    if not any(ok(k,r) for r in roles):return 'none'
    if ok(k,'Joint') and not ok(k,'P40'):return 'gain'
    if ok(k,'P40') and not ok(k,'Joint'):return 'lost'
    return 'same'
category={'all':'全部条件','gain':'Joint 新增达标','lost':'Joint 退化','none':'五种均未通过'}
groups={'chain':'指针读取','phase':'计算与读写交替','stream':'连续读写','dual':'双核同时竞争'}
desc={'gain':'新增达标','lost':'退化','none':'全部超限','same':'结果相同'}
top='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>5.7C · 调度策略逐项对照</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f6f8;color:#142c45;font:16px/1.6 "Microsoft YaHei",sans-serif}main{max-width:1120px;margin:0 auto;padding:36px 24px}
header{border-top:5px solid #991e34;padding:19px 0 8px}h1{font-size:clamp(23px,3vw,33px);margin:7px 0 10px;line-height:1.35}b{color:#981731}p{margin:8px 0}.meta,footer{color:#50637a;font-size:14px}
figure{margin:15px 0 8px;overflow:auto;max-height:68vh;border:1px solid #cfd8e2;background:white}table{font-variant-numeric:tabular-nums;border-spacing:0;width:100%;min-width:805px;text-align:center}th,td{padding:9px 10px;border-bottom:1px solid #dae1e8}
thead th{position:sticky;top:0;background:#152f51;color:white;font-weight:500;z-index:2;font-size:15px}thead th:nth-last-child(2){background:#941b34}
th:first-child{text-align:left;padding-left:16px}tbody th{font-size:14px;font-weight:500}small{display:block;color:#697d91;font-size:12px}
td{font-size:15px;color:#254561}td.fail{background:#fbe9e9;color:#92273c;font-weight:bold}td.pass{background:#edf6f4;color:#155848}td i{font-style:normal;font-size:12px}td small{color:inherit;opacity:.82}.grouprow{background:#e3ebf4;color:#173b66}.grouprow th{font-weight:700}
input{width:1px;height:1px;position:absolute;opacity:0}label{display:inline-block;background:#fff;border:1px solid #c4d2e2;padding:6px 14px;margin:12px 5px 0 0;cursor:pointer;font-size:14px;border-radius:4px}
input:checked+label{background:#15375b;color:#fff;border-color:#15375b}input:focus-visible+label{outline:3px solid #da9d2e}
#gain:checked~figure tbody tr:not(.gain),#lost:checked~figure tbody tr:not(.lost),#none:checked~figure tbody tr:not(.none){display:none}
td:last-child{font-size:13px}tr.lost td:last-child,tr.none td:last-child{color:#96293e}tr.gain td:last-child{color:#00654a}details{margin-top:18px}summary{cursor:pointer;font-weight:bold}article{font-size:15px;color:#394e63}footer{margin:24px 0}
@media(max-width:680px){main{padding:16px 10px}label{padding:6px 8px;margin:6px 2px 0 0}figure{max-height:65vh}body{font-size:14px}}
@media print{main{padding:0}figure{max-height:none;overflow:visible}label,input{display:none}th,td{padding:4px}table{min-width:0}tr{break-inside:avoid}}
</style>
<main><header><div class="meta">现代 SoC 芯片架构设计　/　5.7C 独立验证　/　2026.12.31</div>
<h1>Joint 和 P40 都通过 21 组，但有 8 组结果不同</h1>
<p>Joint 在计算和读写交替时有优势，却在四组指针读取中提前取消了限速。P12 通过 27 组，余下 5 组没有任何受测策略通过。</p></header>
<p class="meta">每格上行是 400 个时段中 CPU 性能不达标的时段数，<b>超过 40 个即超限</b>。下行是双 NPU 完成的计算块数。只有两种方案都达标，才比较其计算量。</p>
'''
for k,v in category.items():
    n=sum(k=='all' or cat(inp)==k for inp in A)
    top+=f'<input type="radio" name="sel" id="{k}" {"checked" if k=="all" else ""}><label for="{k}">{v} · {n}</label>'
top+='<figure><table><thead><tr><th>测试输入</th><th>帧率</th>'+''.join('<th>'+r+'</th>' for r in roles)+'<th>Joint 对 P40</th></tr></thead><tbody>'
for g,name in groups.items():
    sub=[k for k in A if A[k]['group']==g]
    top+='<tr class="grouprow"><th>'+name+' · 达标组数</th><td></td>'+''.join(f'<th>{sum(ok(k,r) for k in sub)}/{len(sub)}</th>' for r in roles)+'<td></td></tr>'
    for k in sub:
        a=A[k];kind=cat(k)
        top+=f'<tr class="{kind}"><th>{h(label(a))}<small>{h(k)}</small></th><td>{h(a["hz"])} Hz</td>'
        for r in roles:
            cls='pass' if ok(k,r) else 'fail';flag='' if ok(k,r) else '<i> 超</i>'
            top+=f'<td class="{cls}">{int(val(k,r)["low"])}{flag}<small>{tiles(k,r):,} 块</small></td>'
        top+='<td>'+desc[kind]+'</td></tr>'
top+='''</tbody></table></figure>
<p class="meta">筛选项比较 Joint 和 P40 的达标情况。“结果相同”表示两者均达标或均超限。I、J 代表不同指针顺序。双核行的 +48、+32 表示每次指针读取增加的整数运算条数。</p>
<details open><summary>为什么 P12 通过最多，却不能直接认定它最快？</summary>
<article><p>F40 按固定 40 周期提供发送机会。访问高度重合时，P40 每 20 μs 交替限制一台 NPU 4 μs，P12 限制 12 μs。Boost 在读写密集时加强到 12 μs，Joint 还允许在判断需求较低时取消额外限制。</p>
<p>在 Joint 和 P12 共同达标的 21 组中，Joint 多完成 17.07% 的块，但 P12 还通过了另外 6 组。在八组计算与读写交替的输入中，Joint、P12 和 Boost 全部通过，Joint 较 Boost 多完成 3.95%。不同的对照不能直接混用。</p></article></details>
<footer>32 种测试条件 × 6 次运行，另有 7 次历史回归未计入。全部 160 次混跑均满足各核全程平均 IPC 和视频连续性要求。数据来自 5.7C 的 inputs.csv 与 summary.csv。</footer></main></html>'''
(d/'5.7C逐项对照.html').write_text(top,encoding='utf8')

