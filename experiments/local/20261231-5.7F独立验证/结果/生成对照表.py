from pathlib import Path
from html import escape
import csv
d=Path(__file__).resolve().parent
def data(n):
    with (d/(n+'.csv')).open(encoding='utf-8-sig') as f:return list(csv.DictReader(f))
roles=['F40','P40','P12','Zero20','Multi12']
groups=[('dual','两核持续指针读取'),('dynamic','核 2 在计算与读取间切换'),('dense','双核中至少一颗做密集读写'),('chain','单核指针读取，数据集中'),('spread','单核指针读取，数据分散'),('stream','单核连续读写')]
A={r['input']:r for r in data('inputs')}
S={r['case']:r for r in data('summary')}
X={k:{r:tuple(int(S[k+'-'+r][col]) for col in ['pass40','low','tiles']) for r in roles} for k in A}
def tag(k):
    x=X[k];t=[]
    if x['Multi12'][0] and not x['Zero20'][0]:t.append('gain')
    if not x['Multi12'][0]:t.append('miss')
    if A[k]['stratum']=='dynamic':t.append('dynamic')
    if A[k]['hz']=='90' and x['Multi12'][0] and x['Zero20'][0] and x['Multi12'][2]<x['Zero20'][2]:t.append('cost')
    return t
def detail(k):
    a=A[k];g=a['stratum']
    where='同一 Bank' if a['bank']==a['cpu2_bank'] else '不同 Bank'
    if g=='dual':return 'K44 + L36 · '+where
    if g=='dynamic':return a['cpu2_program'][1:]+' μs 交替 · '+where
    if g=='dense':return a['program']+' + V5 · 不同 Bank'
    if g=='stream':return '跨 5 行连续读写'
    return '每步增加 '+a['program'][1:]+' 条运算 · '+('均分到 8 个 Bank' if g=='spread' else 'Bank 0')
filters={'all':'全部输入','miss':'五种方案都未通过','gain':'相比 Zero20 新增达标','dynamic':'动态双核','cost':'90 Hz 完成量损失'}
html='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>5.7F · 逐组核对</title><style>
*{box-sizing:border-box}body{margin:0;background:#f5f7fa;color:#172e4c;font:16px/1.65 "Microsoft YaHei",sans-serif}main{max-width:1250px;margin:auto;padding:32px 24px}header{border-top:5px solid #990d24;padding-top:16px}h1{font-size:clamp(21px,3.4vw,34px);line-height:1.35;margin:8px 0}p{margin:7px 0}strong{color:#990d24}.note,footer{font-size:14px;color:#405879}input{position:absolute;opacity:0;width:1px;height:1px}label{display:inline-block;margin:10px 4px 0 0;border-radius:4px;padding:7px 13px;font-size:14px;border:1px solid #b7c6d9;background:white;cursor:pointer}input:checked+label{background:#193c64;color:white}input:focus-visible+label{outline:3px solid #e19532}
figure{margin:14px 0;max-height:66vh;overflow:auto;background:#fff;border:1px solid #c3d1e0}table{width:100%;min-width:810px;text-align:center;border-spacing:0;font-variant-numeric:tabular-nums}
thead th{position:sticky;top:0;background:#193c64;color:white;z-index:2}thead th:nth-last-child(-n+2){background:#8b142b}thead small{font-weight:400;color:#efefef}
th,td{padding:8px 10px;border-bottom:1px solid #d4deea}th:first-child{text-align:left;font-size:14px;padding-left:14px}small{display:block;font-size:12px;color:#61758b}td{background:#edf6f3;color:#11574d}td:nth-child(2){background:white;color:#314e72}td small{color:inherit}td.bad{background:#fbe9ec;color:#92263c;font-weight:bold}td.bad small{font-weight:normal}tbody th{font-weight:500}.grouprow th{background:#dee8f3;color:#123460;font-weight:bold}tr.gain th:first-child{box-shadow:inset 4px 0 #0a7b65}tr.cost th:first-child{box-shadow:inset 4px 0 #b87310}tr.miss td:last-child{font-weight:bold;background:#f9d7da}details{margin-top:12px;font-size:15px}summary{font-weight:700;cursor:pointer}footer{margin:16px 0}
#gain:checked~figure tbody tr:not(.gain),#cost:checked~figure tbody tr:not(.cost),#miss:checked~figure tbody tr:not(.miss),#dynamic:checked~figure tbody tr:not(.dynamic){display:none}
@media(max-width:650px){main{padding:16px 10px}label{padding:5px 7px;font-size:13px}body{font-size:14px}figure{max-height:60vh}}
@media print{main{padding:0}figure{max-height:none;overflow:visible}input,label{display:none}table{min-width:0;font-size:12px}td,th{padding:3px}tr{break-inside:avoid}}
td.pass{background:#edf6f3}td small.diff{font-weight:bold;color:#934407}.caption{display:flex;gap:16px;flex-wrap:wrap;margin:13px 0}.caption span{border-left:3px solid #b92737;padding:0 12px}.caption b{font-size:20px}</style><main><header>
<div class="note">现代 SoC 芯片架构设计　/　5.7F 独立验证　/　2026.12.31</div>
<h1>Multi12 通过 22 组，双核持续集中在同一存储体时仍超限</h1>
<div class="caption"><span>动态双核 <b>6 / 6</b> 达标</span><span>较 Zero20 新增 <b>3</b> 组达标</span><span>90 Hz 共同达标组计算量 <b>−6.72%</b></span></div></header>
<p class="note">每格第一行是 400 个时段中 CPU 性能不达标的时段数，<strong>超过 40 即超限</strong>。第二行是两台 NPU 完成的计算块数。末列附 Multi12 相对 Zero20 的变化，仅在双方均达标且完成量有变化时标出百分比。</p>'''
for key,v in filters.items():
 n=sum(key=='all' or key in tag(k) for k in A)
 html+=f'<input type="radio" name="show" id="{key}" {"checked" if key=="all" else ""}><label for="{key}">{v} · {n}</label>'
html+='<figure><table><thead><tr><th>测试条件<small>24 个条件 · 12 对</small></th><th>帧率</th>'+''.join(f'<th>{r}<small>{sum(z[r][0] for z in X.values())}/24 达标</small></th>' for r in roles)+'</tr></thead><tbody>'
for g,title in groups:
 keys=sorted([k for k,a in A.items() if a['stratum']==g],key=lambda k:(int(A[k]['hz']),k))
 html+='<tr class="grouprow"><th>'+title+' · 通过组数</th><th></th>'+''.join(f'<th>{sum(X[k][m][0] for k in keys)}/{len(keys)}</th>' for m in roles)+'</tr>'
 for k in keys:
  html+='<tr class="'+' '.join(tag(k))+'"><th>'+escape(detail(k))+'<small>'+escape(k)+'</small></th><td>'+A[k]['hz']+' Hz</td>'
  for r in roles:
   ok,n,t=X[k][r];diff=''
   if r=='Multi12' and ok and X[k]['Zero20'][0] and t!=X[k]['Zero20'][2]:
    diff=f'<small class="diff">{100*(t/X[k]["Zero20"][2]-1):+.2f}%</small>'
   html+=f'<td class="{"pass" if ok else "bad"}">{n}{"" if ok else " 超"}<small>{t:,} 块</small>{diff}</td>'
  html+='</tr>'
html+='''</tbody></table></figure>
<p class="note">上方列标题始终显示全部输入的通过数。K44 和 L36 表示两种指针读取程序，分别在每步附加 44 和 36 条整数运算。相同 Bank 使用不同物理页。90 Hz 完成量损失筛选只比较该帧率下两种策略都达标的输入。</p>
<details open><summary>读图时应区分持续竞争和动态竞争</summary>
<p>以 75 Hz 的两核持续指针读取为例，核 0 与核 2 访问不同 Bank 时，Multi12 的不达标时段数为 22，改为同一 Bank 后增至 264。两颗核都访问同一 Bank 但其中一颗交替执行计算与读取时，本批测试仍能达标。</p>
<p>五种策略均每隔 40 周期共享一次发送机会。F40 不额外限速；P40、P12 在高度重合时，每 20 μs 轮流暂停一台 4、12 μs。Zero20 根据读取活动选择 0、4、20 μs。Multi12 增加两核同时中等读取时的 12 μs 档。</p></details>
<footer>包含 24 组新条件，均有对应的无设备传输基准。回归和额外观测检查不计入表中。来源为 inputs.csv 与 summary.csv。</footer></main></html>'''
(d/'5.7F逐组对照.html').write_text(html,encoding='utf8')
