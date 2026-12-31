"""First transition in each direction. Draw the original, measured 20us subinterval."""
from pathlib import Path
import csv
from fractions import Fraction
from svg_utils import SVG,Axis,band
root=Path(__file__).resolve().parent.parent
fs=root/'figures'
def read(p):
    with p.open(encoding='utf8') as f:return list(csv.DictReader(f))
ts=read(root/'transitions.csv');timeline=read(root/'timeline.csv');summ=read(root/'summary.csv')
svg=SVG(1380,812,'控制决定到首次真实作用','主测 P40 的两种换链方向。上轴按 ROI 时间定位反应，下轴只展开真实生效所在的子段。指示线均来自实测。')
v=[]
for j,case in enumerate(('M-B-H0-P40','M-H0-B-P40')):
    t=next(x for x in ts if x['case']==case and x['event']=='1')
    y=116+340*j
    svg.rect(26,y-18,1328,315,'#ffffff','rx="14"')
    svg.text(52,y+14,case+'    '+t['from_state']+' → '+t['to_state'],19,'#142f49','font-weight="700"')
    if not t['t1_us'] or not t['t2_us']:
        svg.text(58,y+68,'无可核对的控制边缘或实际作用，状态 '+t['gate_status'],15);continue
    t0,t1,t2=[float(t[x+'_us']) for x in ('t0','t1','t2')]
    series=[x for x in timeline if x['case']==case and 9900<=int(x['begin_us'])<10600]
    ax=Axis(9900,10600,140,1288)
    svg.text(52,y+57,'五窗 P',13)
    for r in series:
        lo=int(r['begin_us']);hi=int(r['end_us']);enabled=int(r['gate'])
        assert float(r['P'])>0
        v.append(r)
        band(svg,ax,lo,hi,y+37,30,'#bee6e0' if enabled else '#e4edf3')
        svg.text(ax.x(lo+50),y+57,f"{float(r['P']):.4f}",14,'#14344b','text-anchor="middle"')
    ax.draw(svg,y+70,[(u,str(u)) for u in range(9900,10601,100)],'ROI µs')
    for tt,col,hh in [(t0,'#254977',y+24),(t1,'#15766b',y+26)]:
        if 9900<=tt<=10600:svg.line(ax.x(tt),hh,ax.x(tt),y+75,col,2.2)
    svg.text(144,y+120,f'标记 {t0:.3f} µs      第一次改变开关 {t1:.3f} µs      判定延迟 {t1-t0:.3f} µs     浅绿底为门控开启',14)
    begin=t1+((t2-t1-0.0000001)//20)*20
    start=round(begin,6)
    axis=Axis(0,4,140,1288)
    svg.text(52,y+182,'机会',13)
    band(svg,axis,0,4,y+157,39,'#f4e5d3')
    svg.line(140,y+151,140,y+200,'#197765',2.2)
    t=t|{'detail_base':start}
    actual=float(t['t2_us'])-start
    x=axis.x(actual)
    svg.circle(x,y+176,7,'#bd4838')
    svg.text(151,y+149,'子段起点 '+str(start)+' µs',13,'#137067')
    svg.text(1288,y+149,'首次实际作用 '+t['t2_us']+' µs',13,'#bd4838','text-anchor="end"')
    axis.draw(svg,y+198,[(d/2,f'{d/2:g}') for d in range(9)],'相对子段起点 µs')
    detail='首个候选被挡，机会空过' if j==0 else '该机会获准，若沿原轮换掩码则会受限'
    svg.text(145,y+266,'NPU'+str(t['first_npu'])+'    '+detail+'。距决定 '+t['effect_us']+' µs。',15,'#203954')
svg.text(42,796,'旧掩码只用于该机会的局部诊断。后续轨迹可能分歧。P 值显示四位小数，实际判定用精确分数。',13,'#4f6376')
svg.save(fs/'decision_effect.svg')
with (fs/'decision_effect.csv').open('w',encoding='utf8',newline='') as f:
    if v:
        w=csv.DictWriter(f,v[0],lineterminator='\n');w.writeheader();w.writerows(v)
