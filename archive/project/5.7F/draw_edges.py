"""Classroom zoom, actual post-event snapshots for one episode."""
from pathlib import Path
from offlineE import *
import xml.etree.ElementTree as ET
def draw():
    subject='I48-H0-XI48-75'
    rows=[x for x in read('tables/edge_zoom.csv') if x['input']==subject]
    if not rows:return
    req=next(t for t in read('tables/decisions.csv') if t['case']==subject+'-Multi12' and t['width']!=t['zero20_width'])
    rows=rows[:10]
    assert len(rows)==10
    root=ET.Element('svg',attrib={'xmlns':'http://www.w3.org/2000/svg','viewBox':'0 0 1200 688','role':'img'})
    font='Microsoft YaHei, Noto Sans CJK SC, sans-serif'
    def box(x,y,w,h,fill,rx=0):
        ET.SubElement(root,'rect',x=str(x),y=str(y),width=str(w),height=str(h),fill=fill,rx=str(rx))
    def text(x,y,s,size=18,color='#162f43',weight='400',middle=False):
        z=ET.SubElement(root,'text',x=str(x),y=str(y),fill=color,style=f'font-family:{font};font-size:{size}px;font-weight:{weight}',**{'text-anchor':'middle' if middle else 'start'})
        z.text=str(s)
    box(0,0,1200,688,'#f7f8f7')
    text(44,46,'两颗核同时读，下一窗如何改变授权？',30,weight='700')
    text(44,80,subject+'   /   第 '+req['k']+' 窗末决定第 '+req['j']+' 窗    ·    每格 4 μs，100 个共享机会',19)
    for i,c in enumerate([0,2]):
        x=45+565*i
        box(x,104,548,66,'#e6eef1',9)
        text(x+16,132,f"CPU{c}   对 NPU0 / NPU1 的重合度   {req[f'R{c}0']} / {req[f'R{c}1']}",17,weight='600')
        text(x+16,157,f"读服务 {req[f'r{c}']}    读目标 {req[f'h{c}']}    提交 {req[f'i{c}']}",16)
    off=195;step=96
    for i,v in enumerate(rows):
        x=off+i*step
        text(x+44,209,v['multi12_t'],16,middle=True)
    text(45,209,'格起点 / μs',16)
    for idx,(prefix,title) in enumerate([('zero20_','Zero20'),('multi12_','Multi12')]):
        yy=248+175*idx
        text(45,yy+18,title,21,weight='700')
        text(45,yy+47,'暂停对象',16)
        text(45,yy+78,'门控空过',16)
        text(45,yy+109,'NPU 授权',16)
        text(45,yy+140,'视频授权',16)
        for i,v in enumerate(rows):
            x=off+i*step
            mask=int(v[prefix+'mask']);block=int(v[prefix+'blocked'])
            n=int(v[prefix+'n0'])+int(v[prefix+'n1'])
            color='#ffebd9' if mask else '#e1ebe8'
            box(x,yy+24,89,128,color,6)
            for j,label in enumerate([('开放','NPU0','NPU1')[mask],block,n,v[prefix+'video']]):
                text(x+44,yy+47+31*j,label,17,'#9a4216' if mask and j<2 else '#183f4a','700' if j==1 else '400',True)
    text(45,615,'两次实跑按相同 ROI 时刻并排。暂停只限制一台 NPU 的新授权，视频、在途和重试照常。',17)
    text(45,650,'数据来自 edges.jsonl.gz 的 4 μs 实测增量。表中数字是授权或空过次数，未折算成完成块。',16,'#405969')
    p=Path('statsE/plots/first_decision.svg')
    ET.ElementTree(root).write(p,encoding='utf-8',xml_declaration=True);ET.parse(p)
    print('PASS',p)
if __name__=='__main__':draw()
