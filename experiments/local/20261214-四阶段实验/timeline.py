"""Plot closed-loop CPU signals, issue spacing, and completed writes on the same axis."""
from figures import *


def timeline(ph):
    all_rows=read("s2_timeline.csv")
    cycles=keyed('s1_results.csv',('phase','track','policy'))
    first=keyed("s2_first.csv",("layout","phase"))["original",ph]
    pkey='a' if ph=='original' else 'b'
    runs={k:[{tag:int(val) for tag,val in r.items() if tag not in ('flag','phase','policy','action')}
             for r in all_rows if r['phase']==ph and r['policy']==k] for k in (R,G)}
    assert all(len(items)==340 for items in runs.values())
    when=int(first['at_us'])
    j=when//100-1
    a,b=[runs[pol][j] for pol in (R,G)]
    def val(row):
        return row['wait'+str(row['max_core'])]*1e-6
    cap=('原相位下，原反馈让 G 获得更多发出机会' if ph=='original' else '错开半行后，G 的累计进度在后半窗落到 RT 之后')
    intro=(f"第 {when} μs 首次作出不同决定。RT 的 CPU {a['max_core']} 等待比达到 {val(a):.4f}，下段间隔从 24 变为 {first['new_rt']} 周期。"
          f"G 的峰值为 {val(b):.4f}，维持 {first['new_g']} 周期。")
    v=Graph('02'+pkey+'-'+ZH[ph]+'反馈时间线',cap,intro,h=1220)
    left,right=244,1338
    W=right-left
    def x(t):return left+t*W/340
    def tgrid(y1,y2):
        for t in (0,50,100,150,170,200,250,300,340):
            v.line(x(t),y1,x(t),y2,'#91AAB5' if t==170 else GRID,1.55 if t==170 else 1.0)
    for k,(xx,line) in enumerate(((67,'RT  视频优先'),(297,'G  余量与联合检查'))):
        c=COLOR[(R,G)[k]]
        v.line(xx,179,xx+45,179,c,5,'stroke-dasharray="10 5"' if k else '')
        v.txt(xx+55,186,line,21)
    v.rect(610,166,8,23,BAD)
    v.txt(629,186,'单核读缺失等待比超过 1.12 的 100 μs 段',21)
    v.txt(1514,186,'右列为逐核段数',20,DIM,'end')
    for pi,k in enumerate((R,G)):
        top=217+pi*131
        v.txt(68,top+66,SHORT[k],26,COLOR[k],weight=700)
        for cpu in range(4):
            y=top+cpu*27
            v.txt(216,y+18,f'CPU {cpu}  '+('流式' if cpu%2 else '追逐'),18,DIM,'end')
            v.rect(left,y,W,21,SOFT)
            hot=0
            for i,r in enumerate(runs[k]):
                q=r['wait'+str(cpu)]
                if q>1120000:
                    hot+=1
                    v.rect(x(i),y,W/340+.2,21,BAD)
                elif q==1120000:
                    raise RuntimeError('Roundoff at controller threshold. Inspect full ratios on desktop.')
            v.txt(1455,y+18,str(hot),20,align='end')
        tgrid(top,top+102)
    v.txt(69,514,'发出间隔',24,weight=700)
    v.txt(70,543,'周期',20,DIM)
    top,bottom=491,658
    def yy(p):return bottom-(p-16)*(bottom-top)/56
    assert all(16<=r['period']<=72 for sub in runs.values() for r in sub)
    tgrid(top,bottom)
    for valp in [16,24,40,56,68]:
        v.txt(220,yy(valp)+6,str(valp),18,DIM,'end')
        v.line(left,yy(valp),right,yy(valp))
    for k in (R,G):
        pts=[]
        for i,r in enumerate(runs[k]):
            y=yy(r['period'])
            pts.extend(((x(i),y),(x(i+1),y)))
        v.path(pts,COLOR[k],3.7,'stroke-dasharray="10 4"' if k==G else '')
    def final_pair(last,y1,y2):
        gap=abs(y1-y2)
        bump=max(0,(30-gap)/2)
        positions=(y1-bump,y2+bump) if y1<=y2 else (y1+bump,y2-bump)
        for s,k in enumerate((R,G)):
            y=positions[s]
            v.line(right+2,(y1,y2)[s],right+22,y,COLOR[k],1.2)
            v.txt(right+31,y+7,SHORT[k]+'  '+f'{last[s]:,}',20,COLOR[k],weight=600)
    a0,b0=(runs[pol][-1]['period'] for pol in (R,G))
    final_pair((a0,b0),yy(a0),yy(b0))
    for device in (0,1):
        top,bottom=712+device*190,856+device*190
        v.txt(69,top+25,f'NPU {device}',24,weight=700)
        v.txt(70,top+54,'累计完成块',20,DIM)
        def yy(p):return bottom-p*(bottom-top)/10000
        tgrid(top,bottom)
        for n in (0,5000,10000):
            v.txt(220,yy(n)+6,f'{n:,}',18,DIM,'end')
            v.line(left,yy(n),right,yy(n))
        final=[]
        for k in (R,G):
            pts=[(x(0),bottom)]
            total=0
            for i,r in enumerate(runs[k]):
                total+=r['tiles'+str(device)]
                pts.append((x(i+1),yy(total)))
            assert total==int(cycles[ph,k,k][f'npu{device}_tiles'])<=10000
            v.path(pts,COLOR[k],3.8,'stroke-dasharray="10 5"' if k==G else '')
            final.append(total)
        final_pair(final,yy(final[0]),yy(final[1]))
    for t in (0,50,100,150,170,200,250,300,340):
        v.txt(x(t),1084,t//10,20,INK if t==170 else DIM,'middle',700 if t==170 else 400)
    v.txt(right+25,1084,'毫秒',19,DIM)
    v.finish('75 Hz，双 256 周期，每 100 μs 记录一次。等待比按核除以 2 ms CPU-only 校准值。红色标记包含同时超阈值的核，段数不等于实际限速次数。')

if __name__=='__main__':
    for ph in PHASES:timeline(ph)
