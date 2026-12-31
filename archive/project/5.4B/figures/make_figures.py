#!/usr/bin/env python3
"""5.4B paired effects and first low-signal event; no external packages."""
import csv, hashlib, html, json, math
from pathlib import Path

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
INPUTS=('e75O','e75OS500','e75SDn','e75HDn')
T_EXPECT={'e75O':25,'e75OS500':25,'e75SDn':33,'e75HDn':40}
FONT='Microsoft YaHei,Noto Sans CJK SC,Arial,sans-serif'
EPOCH=25_000_000_000;STEP=100_000_000
def esc(s):return html.escape(str(s),quote=True)
def text(x,y,s,size=13,color='#1c344a',extra=''):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" {extra}>{esc(s)}</text>'
def rect(x,y,w,h,fill,extra=''):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" {extra}/>'
def line(x,y,x2,y2,color='#d8e4eb',extra=''):
    return f'<line x1="{x}" y1="{y}" x2="{x2}" y2="{y2}" stroke="{color}" {extra}/>'
def begin(w,h,title,subtitle):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(title)}">',f'<g font-family="{FONT}">',rect(0,0,w,h,'#f4f7fa'),text(32,42,title,24,'#112d46','font-weight="700"'),text(32,70,subtitle,13,'#587084')]
def save(path,svg):path.write_text('\n'.join(svg+['</g></svg>'])+'\n',encoding='utf-8')
def locate(name):
    paths=[p for p in (ROOT/name,ROOT/'tables'/name) if p.is_file()]
    if len(paths)!=1:raise ValueError(f'expected one {name}; found {paths}')
    return paths[0]
def read(path):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write(name,fieldnames,rows):
    with (HERE/name).open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fieldnames,lineterminator='\n');w.writeheader();w.writerows(rows)
def iv(row,k):
    s=row.get(k,'')
    if s in ('','NA','None'):raise ValueError(f'{row.get("case",row.get("pair"))}: missing {k}')
    return int(s)
def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()
def signed(x):return f'{int(x):+d}'
def labelscore(v):
    if v in ('','NA','None'):return 'NA'
    x=float(v)
    if not math.isfinite(x):raise ValueError('nonfinite score')
    return f'{x:.6f}'
def load():
    pp=locate('pairs.csv');tp=locate('timeline.csv');pairs=read(pp);timeline=read(tp)
    if len(pairs)!=24:raise ValueError(f'expected 24 pairs, found {len(pairs)}')
    role={};lookup={}; names=set()
    for p in pairs:
        pid=p['pair'];inp=p['input'];action=p['action'];q=iv(p,'quality')
        if pid in names:raise ValueError('duplicate pair '+pid)
        names.add(pid)
        if inp not in INPUTS or action not in ('fast','slow') or not 0<=q<=3:raise ValueError('bad pair '+pid)
        if iv(p,'T')!=T_EXPECT[inp]:raise ValueError('wrong T '+pid)
        if not 5<=iv(p,'k')<=395 or not 5<=iv(p,'m')<=395:raise ValueError('point outside registered range '+pid)
        for metric in ('low','tiles'):
            if iv(p,'signal_'+metric)-iv(p,'neutral_'+metric)!=iv(p,'diff_'+metric):raise ValueError('paired difference '+pid+' '+metric)
        role.setdefault((inp,action),[]).append(p)
    for inp in INPUTS:
        for a in ('fast','slow'):
            if len(role.get((inp,a),[]))!=3:raise ValueError('missing/extra '+inp+' '+a)
            role[inp,a].sort(key=lambda x:x['pair'])
        all_points=[x for a in ('fast','slow') for p in role[inp,a] for x in (iv(p,'k'),iv(p,'m'))]
        if len(set(all_points))!=12:raise ValueError('reused point '+inp)
    for r in timeline:
        c=r['case'];rel=iv(r,'rel');z=lookup.setdefault(c,{})
        if rel in z:raise ValueError('duplicate timeline segment '+c)
        z[rel]=r
    if len(lookup)!=48:raise ValueError(f'expected 48 intervention timelines, found {len(lookup)}')
    for p in pairs:
        for field,idx in (('signal','k'),('control','m')):
            c=p[field];series=lookup.get(c,{})
            if set(series)!=set(range(-2,6)):raise ValueError('incomplete relative windows '+c)
            for rel,r in series.items():
                if iv(r,'idx')!=iv(p,idx)+rel or iv(r,'T')!=iv(p,'T'):raise ValueError('window alignment '+c)
                expected=iv(p,'T')+((-1 if p['action']=='fast' else 1) if rel==1 else 0)
                if iv(r,'period')!=expected:raise ValueError('period mismatch '+c+' '+str(rel))
                for key in ('mask','hold_mask'):
                    if len(r[key])!=1 or not 0<=int(r[key],16)<=15:raise ValueError('bad mask '+c)
            low=sum(int(int(series[j]['mask'],16)!=0)-int(int(series[j]['hold_mask'],16)!=0) for j in range(1,6))
            tiles=sum(iv(series[j],'tiles')-iv(series[j],'hold_tiles') for j in range(1,6))
            prefix='signal' if field=='signal' else 'neutral'
            if (low,tiles)!=(iv(p,prefix+'_low'),iv(p,prefix+'_tiles')):raise ValueError('5-window reconstruction '+c)
    return pp,tp,pairs,role,lookup

def overview(role):
    s=begin(1680,720,'单窗调速的选时效果','每格对应两次单独的干预。两处先各自减去相同时段 hold，再计算“信号净变化 − 中性净变化”。')
    cols=[('fast',i) for i in range(3)]+[('slow',i) for i in range(3)]
    for j,(act,i) in enumerate(cols):
        x=240+j*232;s.append(text(x+108,112,('提速 T−1' if act=='fast' else '减慢 T+1')+f' · 第{i+1}对',14,'#35536b','text-anchor="middle" font-weight="700"'))
    out=[]
    for i,inp in enumerate(INPUTS):
        y=140+i*126;s.append(text(125,y+50,inp,16,'#24465e','text-anchor="middle" font-weight="700"'))
        s.append(text(125,y+74,f'T={T_EXPECT[inp]} 周期',12,'#647c8e','text-anchor="middle"'))
        for j,(act,n) in enumerate(cols):
            p=role[inp,act][n];x=240+j*232;dl=iv(p,'diff_low');dt=iv(p,'diff_tiles');q=iv(p,'quality')
            s.append(rect(x,y,218,108,'#e4f2ec' if dl<0 else '#fbe6df' if dl>0 else '#eaf0f4','rx="9"'))
            s += [text(x+10,y+22,f'低段差 {signed(dl)}',15,'#237b5a' if dl<0 else '#b34a38' if dl>0 else '#4a6475','font-weight="700"'),
                  text(x+208,y+22,'严格' if q==0 else f'探索 Q{q}',11,'#365b72' if q==0 else '#a4662a','text-anchor="end"'),
                  text(x+10,y+49,f'信号 / 中性  {signed(p["signal_low"])} / {signed(p["neutral_low"])} 段',12,'#35536b'),
                  text(x+10,y+72,f'完成差 {signed(dt)} 块',14,'#1b3b50'),
                  text(x+10,y+93,f'信号 / 中性  {signed(p["signal_tiles"])} / {signed(p["neutral_tiles"])}',11,'#647c8e')]
            out.append({k:p[k] for k in ('pair','input','T','action','band','signal','control','k','m','quality','signal_low','neutral_low','diff_low','signal_tiles','neutral_tiles','diff_tiles')})
    s += [text(32,680,'低段差 <0 表示相对中性点少出现低段。>0 表示更多。色彩只编码低段差，不宣称整体策略收益。',13,'#526b7d'),
          text(32,702,'质量 0 是相位状态与切换标志均匹配。Q1–Q3 为探索对照。是否达标还要核对整窗逐核进度与视频。',13,'#526b7d')]
    save(HERE/'paired_effects.svg',s)
    write('paired_effects_data.csv',['pair','input','T','action','band','signal','control','k','m','quality','signal_low','neutral_low','diff_low','signal_tiles','neutral_tiles','diff_tiles'],out)

def first_pair(pairs,lookup):
    p=next((r for r in pairs if r['pair']=='e75O-fast1'),None)
    if p is None or p['action']!='fast' or p['input']!='e75O':raise ValueError('e75O-fast1 missing')
    s=begin(1430,960,'首对低等待提速与同窗 hold','两条轨迹各自与同一绝对时段的 hold 对比。两个不同选点的原始 IPC 不互相相减。')
    s.append(text(32,98,f'pair {p["pair"]}  ·  质量 Q{p["quality"]}  ·  ROI 绝对起点 25 ms  ·  事件后计数 (左,右]',13,'#526b7d'))
    out=[]
    for panel,(kind,case,point) in enumerate((('信号点',p['signal'],iv(p,'k')),('中性点',p['control'],iv(p,'m')))):
        y=130+panel*374;series=lookup[case];tick=EPOCH+point*STEP
        s += [rect(22,y-15,1386,350,'white','rx="12"'),text(42,y+11,f'{kind}  {case}   ·   k={point}   ·   决策绝对 tick {tick:,} ps',15,'#21455d','font-weight="700"'),
              text(42,y+35,'在 k 窗全部事件结束后调为 T−1。仅 k+1 窗维持，结束后恢复 T。原定槽、在途与重试继续。',12,'#5c7587')]
        headers=[(60,'相对'),(140,'窗号'),(245,'周期'),(350,'S'),(485,'低核掩码'),(735,'总机会'),(985,'NPU 授权'),(1240,'完成块')]
        for x,name in headers:s.append(text(x,y+64,name,12,'#647e8d','text-anchor="middle" font-weight="700"'))
        for j,rel in enumerate(range(-2,6)):
            r=series[rel];yy=y+84+j*27
            if rel>=1:s.append(rect(42,yy-15,1335,24,'#ecf6f2' if rel==1 else '#f3f8fa','rx="4"'))
            if rel==0:s.append(line(45,yy+14,1370,yy+14,'#dc835a','stroke-dasharray="5 4"'))
            vals=[(60,f'{rel:+d}'),(140,r['idx']),(245,r['period']),(350,labelscore(r['score'])),(485,r['mask']+' / '+r['hold_mask']),(735,r['slots']+' / '+r['hold_slots']),(985,r['npu_grants']+' / '+r['hold_npu_grants']),(1240,r['tiles']+' / '+r['hold_tiles'])]
            for x,v in vals:s.append(text(x,yy+2,v,12,'#1f5469' if rel==1 else '#315368','text-anchor="middle"'))
            out.append(dict(pair=p['pair'],series='signal' if panel==0 else 'control',**{k:r[k] for k in ('case','idx','rel','T','period','score','leader','mask','hold_mask','slots','hold_slots','npu_grants','hold_npu_grants','tiles','hold_tiles')}))
        prefix='signal' if panel==0 else 'neutral'
        s.append(text(42,y+310,f'相对各自 hold 的后五窗低段变化为 {signed(p[prefix+"_low"])}，完成 {signed(p[prefix+"_tiles"])} 块。',13,'#315368'))
    s.append(text(32,930,'掩码、机会、授权和块数按“动作 / hold”排列。浅色为 k+1 至 k+5，深色首窗为唯一调速窗。掩码位 i 对应 CPU i低于 90%。',13,'#526b7d'))
    save(HERE/'first_low_timeline.svg',s)
    write('first_low_timeline_data.csv',['pair','series','case','idx','rel','T','period','score','leader','mask','hold_mask','slots','hold_slots','npu_grants','hold_npu_grants','tiles','hold_tiles'],out)

def main():
    pp,tp,pairs,role,lookup=load();overview(role);first_pair(pairs,lookup)
    (HERE/'图注.md').write_text('''# 5.4B 图注与口径\n\n用 `python3 -B figures/make_figures.py` 读取本批 `pairs.csv` 和 `timeline.csv`。脚本先检查四输入、每输入各 3 对提速与 3 对减慢、T、各点唯一、48 条 8 窗轨迹、每段周期、及各后 5 窗相对同刻 hold 的低段和完成块差。缺数据即报错。\n\n- `paired_effects.svg`：24 对，单个点先减对应同输入、同时段 hold。图中的低段差和完成差再做信号净变化减中性净变化。低段差负表示相对中性对照更少。绿色只编码这个数。Q0 为严格相位匹配。Q1–Q3 为探索。\n- `first_low_timeline.svg`：预指定 `e75O-fast1` 的信号与中性两次实跑，分别给 k−2 至 k+5，同一行的动作与 hold 为同一绝对时段。k 窗结束后换 T−1，仅下一窗生效，再恢复。不对不同时刻的原始 IPC 求差。掩码位 i 对应 CPU i 的同窗严格低于 90%。\n\n后5窗均含 k+1，且每条动作曲线只相对其自身 hold 计量。不同选点和同源前后窗并不构成独立重复。图形仅为已登记的开发点，不外推整轮在线收益或声称因果泛化。原始表和时间线留在本批目录。\n''',encoding='utf-8')
    meta={'pairs':str(pp.relative_to(ROOT)),'pairs_sha256':digest(pp),'timeline':str(tp.relative_to(ROOT)),'timeline_sha256':digest(tp),'pair_count':len(pairs),'timeline_cases':len(lookup),'timeline_rows':sum(map(len,lookup.values())),'svg':['paired_effects.svg','first_low_timeline.svg']}
    (HERE/'figures_manifest.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(meta,ensure_ascii=False))
if __name__=='__main__':main()
