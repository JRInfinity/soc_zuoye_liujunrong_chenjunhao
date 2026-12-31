"""Aggregate displays for a finite set of pre-registered pairs, not inferential samples."""
from pathlib import Path
import csv,html
R=Path(__file__).resolve().parent;T=R/'tables'
def read(f):return list(csv.DictReader((T/f).open()))
roles=['F40','P40','P12','Boost','Joint']
rows=read('summary.csv')
cases={r['case']:r for r in rows}
items=[r for r in rows if r['role']=='U']
assert len(items)==32
def text(x,y,s,size=15,color='#17324d',weight=400,align='start'):
    return f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{color}" text-anchor="{align}">{html.escape(s)}</text>'
def rect(x,y,w,h,c,r=4):return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{c}" rx="{r}"/>'
pic=['<svg xmlns="http://www.w3.org/2000/svg" width="1160" height="1442" viewBox="0 0 1160 1442"><g font-family="Microsoft YaHei,Noto Sans CJK SC,Arial,sans-serif">',rect(0,0,1160,1442,'#f7f9fc'),text(44,53,'同一输入下，哪些策略能同时满足三项要求？',29,weight=700),text(44,88,'每格为 400 窗中至少一核低于相应 U 九成的窗数。绿色为联合达标，橙色为未通过。',18),text(44,123,'全程逐核 ≥ 90%    /    低窗 ≤ 40    /    两路视频零损失',16,'#506477')]
xs=[400+150*j for j in range(5)]
for x,role in zip(xs,roles):pic.append(text(x,165,role,20,weight=700,align='middle'))
y=178;prev=None
groups={'chain':'依赖链','phase':'交替','stream':'连续','dual':'双核'}
for a in items:
    if a['group']!=prev:
        y+=12;prev=a['group'];pic.append(text(44,y+22,groups[prev],16,weight=700))
    pic.append(text(132,y+22,a['input'],16))
    for x,m in zip(xs,roles):
        r=cases[a['input']+'-'+m]
        ok=r['pass40']=='1'; bad=int(r['low_slices'])
        pic.extend([rect(x-69,y,138,30,('#d6f0e8' if ok else '#f9dec9')),text(x,y+21,str(bad),17,'#125c4d' if ok else '#903c14',600,'middle')])
    y+=34
y+=18
pic.append(text(44,y+20,'通过输入数',18,weight=700))
for x,m in zip(xs,roles):pic.append(text(x,y+20,str(sum(r['pass40']=='1' for r in rows if r['role']==m))+' / 32',20,weight=700,align='middle'))
pic+= [text(44,1396,'5.7C  ·  实测汇总自 tables/summary.csv    |    同程序的布局和刷新率为配对条件，不能当作独立重复。',15,'#506477'),'</g></svg>']
(T/'joint_coverage.svg').write_text(''.join(pic),encoding='utf8')
