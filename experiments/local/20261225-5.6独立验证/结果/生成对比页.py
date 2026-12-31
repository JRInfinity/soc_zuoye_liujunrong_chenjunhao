from pathlib import Path
from html import escape as e
import csv
root=Path(__file__).resolve().parent
def get(name):
    with (root/name).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
html=['''<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>共享内存调度 · 5.6 逐场景对比</title>
<style>
body{margin:0;background:#f5f7f8;color:#192d41;font:16px/1.65 "Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}main{max-width:1060px;margin:auto;padding:36px 5%}h1{font-size:clamp(26px,4vw,40px);line-height:1.35;letter-spacing:-.04em;margin:.45em 0}h2{margin:42px 0 4px;font-size:24px;border-top:3px solid #154b62;padding-top:18px}h3{font-size:17px;margin-top:26px}p{max-width:880px;margin:10px 0 16px}a,small{color:#076a68}small{font-weight:bold;letter-spacing:.08em}nav{display:flex;gap:18px;flex-wrap:wrap}table{width:100%;border-collapse:collapse;white-space:nowrap;font-size:14px;background:white}th,td{text-align:right;padding:9px 12px;border-bottom:1px solid #dae3e9}th{font-weight:500;background:#e6edf2}td:first-child,th:first-child{text-align:left}tr.best{color:#00665b;background:#e0f4ed;font-weight:700}tr.fail{color:#963816;background:#fff1e9}.box{overflow:auto}summary{cursor:pointer;padding:10px 0;font-size:15px}details{border-bottom:1px solid #d5dfe6}details[open]{margin-bottom:10px}summary span{float:right;font-weight:bold;color:#963816}.bar{display:inline-block;width:92px;height:9px;background:#edf2f4;vertical-align:middle;margin-left:12px}.bar b{display:block;height:100%;background:#357a82}.fail .bar b{background:#bf5731}.fine{font-size:14px;color:#4c6271}footer{margin:40px 0 10px} @media(max-width:650px){th,td{padding:7px}.bar{display:none}summary span{float:none;display:block}}@media print{body{background:white}.box{overflow:visible}.bar{display:none}details:not([open]){display:none}}
</style><main><small>现代 SoC 芯片架构设计　/　FINAL PROJECT　/　5.6</small>
<h1>静态留出中 P40 保住了四个失败点<br>动态留出中 F40 达标且吞吐最高</h1>
<p>若系统只能采用一套反馈规则，推荐 P40。以下按相同程序和测量条件分组，点击任一输入查看逐策略原值。绿色标出全组达标方案中的最高完成量，橙色标出未覆盖全部输入的方案或单次失败。</p>
<nav><a href="#C">静态 20 组</a><a href="#D">动态 16 组</a><a href="#B">错时对照</a><a href="#A">跨批核查</a></nav>
<p class="fine">联合达标要求四核全程分别保留至少 90% IPC、两路视频零丢行，且 400 个 100 μs 窗中最多 40 个窗有核低于 90%。以下 C、D 的全窗和视频均过线。阈值 20 仅作敏感性分析。</p>
<p class="fine">F40、F42 为固定间隔。P40 在 CPU 与单台 NPU 的最大 Bank 重合度超过 0.85 时轮换限速。PS40 再加高等待短时减速。RR40 全程轮换。Once40 在 500 μs 时判断一次。</p>''']
def table(head,rows):
    html.append('<div class="box"><table><thead><tr>'+''.join('<th>'+x+'</th>' for x in head.split('|'))+'</tr></thead><tbody>')
    for tag,row in rows:
        html.append('<tr class="'+tag+'">'+''.join('<td>'+str(x)+'</td>' for x in row)+'</tr>')
    html.append('</tbody></table></div>')
def tiles(r):return int(r['npu0_tiles'])+int(r['npu1_tiles'])
def low(v):
    return f'{v}<span class="bar"><b style="width:{min(100,int(v)*100/60):.1f}%"></b></span>'
for g,title,note,best in [('C','单链静态 · 20 组','F40 的 4 个失败点均为 75 Hz 且核 0 全部访问 Bank 0 或 Bank 1。P40 对同样 20 组全过的 F42 多完成 10.76%。在 F40 也通过的 16 组内，P40 少完成 2.15%。','P40'),('D','双链动态 · 16 组','P40 在 32 次换链都正确响应。相较 F40，低窗从 225 降至 163，完成量降低 4.90%。相较 Once40，低窗少 22 个，仅多完成 95 块。','F40')]:
    html.append(f'<h2 id="{g}">{g}　{title}</h2><p>{note}</p>')
    groups=get(g+'_coverage.csv')
    table('策略|联合达标|若上限 20|低窗合计|单次最多低窗|总完成块¹|最长停顿 μs', [('best' if r['role']==best else 'fail' if r['pass40']!=r['n'] else '', [r['role'],r['pass40']+'/'+r['n'],r['pass20']+'/'+r['n'],r['low_slices'],low(r['worst_low']),f"{int(r['raw_tiles']):,}",r['max_gap']]) for r in groups])
    html.append('<p class="fine">¹ 此列保留未过线用例的完成量。比较相同达标输入请查 <a href="'+g+'_common.csv">配对表</a>。低窗横条统一以 60 个窗为满格。</p><h3>展开逐例结果</h3>')
    rows=get(g+'_roles.csv')
    for name in dict.fromkeys(r['input'] for r in rows):
        a=[r for r in rows if r['input']==name and r['role']!='U']
        u=a[0]; fails=[r['role'] for r in a if r['pass40']=='0']
        lay=u['layout']
        lay=('Bank 0 / 1 页数 '+lay[1:].replace('_',' / ')) if g=='C' else ('均衡 → 集中 → 均衡' if lay=='M-B-H0' else '集中 → 均衡 → 集中')
        flag='<span>'+','.join(fails)+' 未过线</span>' if fails else ''
        html.append(f'<details><summary>{flag}种子 {u["seed"]}　{u["hz"]} Hz　{lay}　首次流式 {u["phase"]} μs</summary>')
        table('策略|最慢核保留率|低窗|门控窗|减速窗|NPU 0 块|NPU 1 块|总块|达标', [('fail' if r['pass40']=='0' else '',[r['role'],f"{min(float(r['cpu%d_ratio'%i]) for i in range(4)):.2%}",low(r['low_slices']),r['gate_windows'],r['pulses'],r['npu0_tiles'],r['npu1_tiles'],tiles(r),'是' if r['pass40']=='1' else '否']) for r in a])
        html.append(f'<p class="fine">配对分母　{e(u["base_case"])}</p></details>')
html.append('<h2 id="B">B　按原门控时长移动执行时刻</h2><p>开发种子 e，保持 4 个场景各自的门控时长。P40 把更多保护放在热点阶段。两个错时对照用到了整轮记录，只供归因。</p>')
v=get('B_timing.csv')
def total(mode,k):return sum(int(r[k]) for r in v if r['role']==mode)
table('调度|集中低窗|其余低窗|全程低窗|总块', [('',[k,total(k,'hot_low'),total(k,'low_slices')-total(k,'hot_low'),total(k,'low_slices'),total(k,'tiles')]) for k in ['P40','shift100','shift198']])
html.append('<h2 id="A">A　程序和计量起点的影响</h2><p>开发种子 e，表中为 F40 各布局的低窗数。双链程序即使继续访问同一条链也已经达标。</p>')
v={r['case']:r for r in get('A_roles.csv')}
table('核 0 集中位置|单链 25 ms 起|单链 30 ms 起|双链不换游标|双链实际换行',[('',[k]+[v[f'A{i}-{k}-F40']['low_slices'] for i in range(1,5)]) for k in ['H0','H1']])
html.append('<footer>原始精简表　<a href="C_roles.csv">静态逐例</a>　<a href="D_roles.csv">动态逐例</a>　<a href="D_latency.csv">动态时延</a>　<a href="acceptance.csv">验收</a><p class="fine">单通道 gem5 合成负载，单次 40 ms。g、h 为冻结的两条新指针顺序。动态组只验证 Bank 0 热点。两组分开计分。</p></footer></main></html>')
(root/'逐场景对比.html').write_text('\n'.join(html),encoding='utf8')
