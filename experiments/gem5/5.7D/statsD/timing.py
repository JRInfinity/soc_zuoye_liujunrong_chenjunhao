"""Pedagogic excerpts from executed 100 us records, not an inferred schedule."""
from pathlib import Path
from itertools import groupby
import csv,gzip,sys,xml.etree.ElementTree as ET
from html import escape
R=Path(__file__).resolve().parents[1]
T=R/(sys.argv[1] if len(sys.argv)>1 else 'tables')
target=T if T.name!='tables' else R/'statsD/plots_final'
focus=['I40-H0-75-Joint','I40-H0-75-Zero12','D200-H0-75-Boost','D200-H0-75-Zero12','D200-H0-75-Zero20']
data={}
for path in [R/'baseline/C.csv.gz',T/'windows.csv.gz']:
    with gzip.open(path,'rt',encoding='utf8',newline='') as f:
        for key,src in groupby(csv.DictReader(f),lambda row:row['case']):
            if key in focus:data[key]=list(src)[:20]
assert set(data)==set(focus)
navy='#17344B';slate='#475F70';orange='#B35819';teal='#007665';red='#B32F28'
widths={0:('#F1F4F7',slate),4:('#C2DEF3',navy),12:('#176B94','white'),20:('#14324C','white')}
svg=['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1260 860" width="1260" height="860" role="img">',
'<title>前 2 ms 内的服务量与实测限速宽度</title><rect width="1260" height="860" fill="white"/>',
'<g font-family="Microsoft YaHei, Noto Sans CJK SC, sans-serif">']
def txt(x,y,s,f=15,c=navy,b=False,mid=False):
    svg.append(f'<text x="{x}" y="{y}" font-size="{f}" fill="{c}" font-weight="{650 if b else 400}" text-anchor="{"middle" if mid else "start"}">{escape(str(s))}</text>')
def rect(x,y,w,h,c):
    svg.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{c}" rx="3"/>')
def line(x1,y1,x2,y2,col):
    svg.append(f'<path d="M{x1} {y1} L{x2} {y2}" stroke="{col}" stroke-width="1.6" stroke-dasharray="4 4"/>')
txt(36,46,'什么时候该放宽保护？',29,navy,True)
txt(36,79,'5.7D    /    两条输入的前 2 ms    /    每列 100 μs    /    数字为实际暂停一台 NPU 新授权的时长（μs／20 μs）',17,slate)
x0=229;dx=49
def ticks(y):
    txt(36,y,'第几窗',14,slate)
    for j in range(20):txt(x0+j*dx+22,y,j+1,14,slate,False,True)
def lineof(y,label,key):
    txt(36,y+27,label,17,navy,True)
    for j,r in enumerate(data[key]):
        x=x0+j*dx
        w=int(r['width']);bg,fg=widths[w]
        rect(x,y,45,41,bg)
        txt(x+22,y+26,w,16,fg,True,True)
        if r['mask']!='0':rect(x+5,y+34,35,4,red)
def reads(y,key,field,label):
    txt(36,y+18,label,15,slate)
    for j,r in enumerate(data[key]):
        x=x0+j*dx
        z=int(r[field])
        txt(x+22,y+18,z,13,teal if z==0 else slate,True,True)
def mark(y1,y2):
    x=x0+dx*5-2
    line(x,y1,x,y2,orange)
txt(36,138,'01    I40-H0-75    持续有读请求',21,navy,True)
ticks(171)
a=data[focus[0]][4]
assert a['reads0']=='671' and a['targets0']=='672' and a['cpu0_inst']=='28858'
reads(184,focus[1],'reads0','Zero12 核 0 数据读')
lineof(222,'Joint',focus[0]);lineof(271,'Zero12',focus[1]);mark(151,315)
txt(36,344,'第 5 窗两次运行的核 0 都有 671 次数据读、672 个 L1D 目标、28,858 条提交。第 6 窗开始执行不同动作。',16,slate)
txt(36,411,'02    D200-H0-75    计算与流式读写每 200 μs 交替',21,navy,True)
ticks(447)
reads(458,focus[3],'reads0','Zero12 核 0 数据读')
reads(488,focus[3],'targets0','Zero12 核 0 读目标')
lineof(529,'Boost',focus[2]);lineof(578,'Zero12',focus[3]);lineof(627,'Zero20',focus[4]);mark(427,671)
txt(36,709,'活动来自刚结束的 100 μs。每个方格表示当前窗已执行的动作，下一窗才会响应新读数。',16,slate)
rect(36,747,28,5,red)
txt(78,755,'任一核 IPC 保留率低于 90%',15)
line(370,737,370,762,orange)
txt(387,755,'前 500 μs 结束',15)
txt(36,798,'核 0 读服务与读目标只取标明的运行。低窗按各自实际提交与同输入 U 打分，不能从某条运行推算其他运行的结果。',15,slate)
txt(36,831,'数据可查 tables/timing_excerpt.csv，时间范围为 ROI 的 (0, 2000] μs。',14,slate)
svg.append('</g></svg>')
buf='\n'.join(svg)+'\n';ET.fromstring(buf)
(target/'04_实际动作.svg').write_text(buf,encoding='utf8')
with (T/'timing_excerpt.csv').open('w',newline='',encoding='utf8') as f:
    w=csv.DictWriter(f,fieldnames='case slice begin_tick end_tick cpu0_state reads0 targets0 cpu0_inst P width matched quiet dense first_block_tick blocked npu0 npu1 tiles0 tiles1 mask'.split(),lineterminator='\n',extrasaction='ignore')
    w.writeheader()
    for z in focus:w.writerows(data[z])
print('PASS timing example 5 x 20 measured windows')
