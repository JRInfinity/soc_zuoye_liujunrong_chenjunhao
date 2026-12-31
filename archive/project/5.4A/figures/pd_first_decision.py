#!/usr/bin/env python3
"""Read one measured P-D decision and make a self-contained classroom SVG."""
import csv, gzip, hashlib, html, json
from fractions import Fraction
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
CASE='e75B1024_000-pd'
RUN=ROOT/'runs'/CASE/'attempt-01'
EXEC=ROOT/'analysis'/CASE/'attempt-01'/'execution.csv'
EPOCH=25_000_000_000
US=1_000_000
FONT='Microsoft YaHei,Noto Sans CJK SC,Arial,sans-serif'
def check(v,message):
    if not v:raise ValueError(message)
def e(v):return html.escape(str(v),quote=True)
def t(x,y,s,size=14,color='#1e374e',extra=''):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" {extra}>{e(s)}</text>'
def rect(x,y,w,h,color,extra=''):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{color}" {extra}/>'
def line(x1,y1,x2,y2,color='#c7d7e2',width=2,extra=''):
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="{width}" {extra}/>'
def labels(keys,values):
    check(len(keys)==len(values),'gate schema length mismatch');return dict(zip(keys,values))
def filesha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def one(items,predicate,name):
    out=[x for x in items if predicate(x)]
    check(len(out)==1,f'{name}: expected one, got {len(out)}')
    return out[0]
def main():
    schema=json.loads((RUN/'probe_schema.json').read_text(encoding='utf-8'))
    with (RUN/'bank_decisions.jsonl').open(encoding='utf-8') as f: decisions=[json.loads(x) for x in f]
    with (RUN/'first_block.jsonl').open(encoding='utf-8') as f: blocks=[json.loads(x) for x in f]
    with gzip.open(RUN/'edges.jsonl.gz','rt',encoding='utf-8') as f: edges=[json.loads(x) for x in f]
    with EXEC.open(encoding='utf-8-sig',newline='') as f: execution=list(csv.DictReader(f))
    d=one(decisions,lambda x:x['t']==500,'decision t=500')
    fb=one(blocks,lambda x:x[0]==500,'first block t=500')
    edge=one(edges,lambda x:x[0]==500,'edge 500')
    end=one(edges,lambda x:x[0]==600,'edge 600')
    row=one(execution,lambda x:x['start_us']=='500','execution 500')
    gate=schema['gate'];begin=labels(gate,edge[1]);finish=labels(gate,end[1])
    before=labels(gate,fb[1]);after=labels(gate,fb[2])
    check(begin['tick']==EPOCH+500*US and finish['tick']==EPOCH+600*US,'absolute time mismatch')
    check(begin['mask']==0 and edge[2]==1 and begin['period']==40,'first post-boundary mask/period')
    check(begin['next_slot']==begin['tick']+40_000,'queued next slot shifted')
    check(before['mask']==1 and after['mask']==1 and before['next_slot']==after['tick'],'first blocked slot not continuous')
    check(after['blocked0']-before['blocked0']==1 and after['gate_idle']-before['gate_idle']==1 and after['grants']==before['grants'],'first gate blocking mismatch')
    check(int(row['first_block_tick'])==after['tick'] and int(row['delay_ps'])==after['tick']-begin['tick'] and row['device']=='0','first block disagree with analysis')
    deltas={k:finish[k]-begin[k] for k in ('slots','grants','gate_idle','natural_idle','grant0','grant1','grant_isp','grant_display')}
    check([deltas[k] for k in ('slots','grants','gate_idle','grant0','grant1')]==[int(row[k]) for k in ('slots','grants','blocked','npu0','npu1')],'execution endpoint mismatch')
    check(deltas['grants']==sum(deltas[k] for k in ('grant0','grant1','grant_isp','grant_display')),'grant sum mismatch')
    check(deltas['slots']==deltas['grants']+deltas['gate_idle']+deltas['natural_idle'],'slot sum mismatch')
    vectors=d['vectors'];totals=list(map(sum,vectors));check(totals==d['n'] and len(vectors)==6,'source vector totals')
    check(all(len(v)==16 for v in vectors) and all(n>=32 for n in totals),'ineligible sources')
    def dot(i,j):return Fraction(sum(x*y for x,y in zip(vectors[i],vectors[j])),totals[i]*totals[j])
    r0=[dot(i,4) for i in range(4)];r1=[dot(i,5) for i in range(4)]
    Ai=[(a+b)/2 for a,b in zip(r0,r1)];Di=[a-b for a,b in zip(r0,r1)]
    Pi=[max(a,b) for a,b in zip(r0,r1)]
    check([str(x) for x in Ai]==d['Ai'] and [str(x) for x in Di]==d['D'] and [str(x) for x in Pi]==d['Pi'],'exact overlap mismatch')
    check(str(max(Ai))==d['A'] and str(max(Pi))==d['P'] and max(Pi)>Fraction(17,20),'P threshold mismatch')
    v0=sum(x>Fraction(1,4) for x in Di);v1=sum(x<Fraction(-1,4) for x in Di)
    check((v0,v1)==(d['v0'],d['v1'])==(1,0) and d['on']==1 and d['action']=='0','direction decision mismatch')
    # Before the first blocked slot, each earlier opportunity in this case
    # happened to go to the ISP. This is measured, not a priority guarantee.
    pre={k:before[k]-begin[k] for k in ('slots','grants','grant0','grant1','grant_isp','grant_display')}
    check(pre==dict(slots=25,grants=25,grant0=0,grant1=0,grant_isp=25,grant_display=0),'pre-block measured grants changed')
    W,H=1440,1060
    s=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="P-D 首次决策实测时间线">',f'<g font-family="{FONT}">',rect(0,0,W,H,'#f3f7fb'),
       t(38,45,'P-D 首次决策：从过去五窗到真实受挡',25,'#102d45','font-weight="700"'),
       t(38,75,f'{CASE}  ·  75 Hz  ·  40 周期  ·  计量窗口 40 ms',14,'#5d7386'),
       rect(30,96,1380,143,'white','rx="12"'),
       t(52,125,'时间基准',17,'#25455e','font-weight="700"'),
       t(52,154,'绝对 ROI 起点 25,000,000,000 ps = 25.000 ms；下方相对时间从 ROI 起点计。',15),
       t(52,182,'(0,500] μs：累计前五个已结束的 100 μs 窗。只取已安排 DRAM 突发，CPU 用自身数据读；NPU 为读写合计。',14),
       t(52,210,'同 tick 先执行原事件并取快照，再切换掩码；既有请求、重试与原定槽不撤销。',14,'#526b80'),
       rect(30,255,1380,260,'white','rx="12"'),t(52,287,'① 精确统计与判定（控制点 500 μs）',17,'#25455e','font-weight="700"')]
    for x,label in ((80,'来源'),(260,'已安排突发'),(490,'Rᵢ₀'),(650,'Rᵢ₁'),(810,'Aᵢ'),(970,'Dᵢ'),(1160,'方向票')):s.append(t(x,319,label,12,'#6b8191','text-anchor="middle"'))
    for i in range(4):
        y=347+i*27;vote='挡 0' if Di[i]>Fraction(1,4) else ('挡 1' if Di[i]<Fraction(-1,4) else '无票')
        for x,v in ((80,f'CPU{i}'),(260,totals[i]),(490,str(r0[i])),(650,str(r1[i])),(810,str(Ai[i])),(970,str(Di[i])),(1160,vote)):
            s.append(t(x,y,v,13,'#b25137' if x==1160 and vote!='无票' else '#253e53','text-anchor="middle"'))
    s += [t(52,485,f'NPU0 {totals[4]:,} 笔；NPU1 {totals[5]:,} 笔。A = {d["A"]}；P = {d["P"]} > 17/20 → 开启。',14,'#285b72','font-weight="700"'),
          t(52,506,'D0=1 > 1/4，挡0票 1、挡1票 0 → 仅限制 NPU0。其他核无方向票。',14,'#285b72'),
          rect(30,531,1380,253,'white','rx="12"'),t(52,562,'② 实际事件时间线',17,'#25455e','font-weight="700"'),
          t(52,588,'为看清纳秒级事件与 100 μs 统计窗，下方为分段示意，并非统一线性横轴。',13,'#718495'),
          line(98,627,1340,627,'#9eb9c8',3)]
    points=[(100,'500.000 μs','采样后设置掩码 1','tick 25,500,000,000 ps'),
            (395,'500.040 μs','下一原定槽执行','tick 25,500,040,000 ps'),
            (705,'501.040 μs','首个 NPU0 候选受挡','tick 25,501,040,000 ps'),
            (1030,'504.000 μs','首个 4 μs 门控段结束','解除掩码，后续按原节拍'),
            (1330,'600.000 μs','本窗统计结束','再做下一次反馈')]
    for x,top,mid,bot in points:
        s += [f'<circle cx="{x}" cy="627" r="6" fill="#d27749"/>',t(x,654,top,13,'#234960','text-anchor="middle" font-weight="700"'),t(x,679,mid,12,'#38566b','text-anchor="middle"'),t(x,703,bot,11,'#6a8090','text-anchor="middle"')]
    s += [t(52,746,'500.040–501.000 μs：25 个机会均获准给 ISP；首个阻挡发生在下一槽，不代表掩码启动时已阻挡。',14,'#526b80'),
          rect(30,801,1380,215,'white','rx="12"'),t(52,832,'③ 首个控制窗 (500,600] μs 的实际授权',17,'#25455e','font-weight="700"'),
          t(52,864,f'共 {deltas["slots"]:,} 个机会：{deltas["grants"]:,} 次获准、{deltas["gate_idle"]} 次因掩码空过、{deltas["natural_idle"]} 次自然空过。',15),
          t(52,894,f'NPU0 {deltas["grant0"]}  ·  NPU1 {deltas["grant1"]}  ·  ISP {deltas["grant_isp"]}  ·  Display {deltas["grant_display"]}；四源合计 {deltas["grants"]:,}。',15),
          t(52,924,'获准是仲裁器给出的新请求授权，不等于总线接收、响应，亦不等于 DRAM 服务完成。',14,'#9b523d'),
          t(52,958,'来源：bank_decisions.jsonl、edges.jsonl.gz、first_block.jsonl 与独立 execution.csv。',13,'#657d8e'),
          t(52,985,'此图只解释一次真实决策；不从一次重合或一次受挡推断因果收益。',13,'#657d8e'),'</g></svg>']
    out=HERE/'pd_first_decision.svg';out.write_text('\n'.join(s)+'\n',encoding='utf-8')
    evidence={'case':CASE,'t_us':500,'roi_start_ps':EPOCH,'window':'(0,500] us','decision':d,'next_slot_ps':begin['next_slot'],
              'first_block_ps':after['tick'],'first_block_delay_ps':after['tick']-begin['tick'],'pre_block_grants':pre,'first_control_window':deltas,
              'sources':{str(p.relative_to(ROOT)):filesha(p) for p in (RUN/'bank_decisions.jsonl',RUN/'first_block.jsonl',RUN/'edges.jsonl.gz',RUN/'probe_schema.json',EXEC)},
              'svg_sha256':filesha(out)}
    (HERE/'pd_first_decision_evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (HERE/'pd_first_decision_command.txt').write_text('python3 -B figures/pd_first_decision.py\n',encoding='utf-8')
    print(json.dumps({'case':CASE,'output':str(out),'first_block_ps':after['tick'],'new_grants':deltas,'validated':True},ensure_ascii=False))
if __name__=='__main__':main()
