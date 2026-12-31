"""Measured readiness, grant and ACK times. Times are relative to THIS tile's own compute start."""
from math import ceil
from figures import Graph,INK,DIM,GRID,BLUE,TEAL,GOLD,BAD,SOFT,PAPER
from auditlib import keyed,read


def plot():
    timings=keyed('s4c_events_checked.csv',('cycles','granularity','tile','row'))
    totals=keyed('s4c_time_breakdown.csv',('cycles','granularity','tile'))
    assert len(timings)==128 and len(totals)==8
    g=Graph('04C-输出行与真实写响应','每一行结果从就绪到写响应的实际时间',
            '单 NPU 功能测试，非对称输入的第一块。各自从开始计算时计时，每行写回 64 B，横轴单位为 ns。',w=1600,h=1294)
    y=177
    g.rect(70,y-8,14,14,BLUE)
    g.txt(96,y+7,'行就绪',23)
    g.dot(310,y-1,TEAL,7)
    g.txt(330,y+7,'获准发出',23)
    g.line(547,y,585,y,BAD,5)
    g.txt(596,y+7,'等互连接受',23)
    g.line(855,y-11,855,y+10,INK,4)
    g.txt(875,y+7,'收到写响应',23)
    g.line(1090,y-1,1140,y-1,GOLD,3,'stroke-dasharray="6 4"')
    g.txt(1155,y+7,'计算结束',23)
    g.txt(1532,y+7,'行号从 0 起',21,DIM,'end')
    for band,c in enumerate(('256','47')):
        top=245+band*490
        tail=max(int(t['response_relative_ps'])/1000 for (d,m,tile,j),t in timings.items() if d==c and tile=='0')
        tick=100 if tail>400 else 50 if tail>160 else 25
        limit=ceil(tail/tick)*tick
        if limit/tick>9:tick*=2;limit=ceil(tail/tick)*tick
        for k,m in enumerate(('block','row')):
            x0=125+746*k
            x1=x0+641
            scale=lambda t:x0+t*(x1-x0)/limit
            row_y=lambda j:top+50+j*18.5
            a=totals[c,m,'0']
            title='整块就绪' if not k else '按行就绪'
            g.txt(x0-53,top,f'{c} 周期　·　'+title,27,weight=700)
            g.txt(x1,top,f"计算结束前获准 {a['early_write']} / 16 行",21,DIM,'end')
            g.rect(x0,top+32,scale(int(c))-x0,314,SOFT)
            for t in range(0,limit+1,tick):
                g.line(scale(t),top+32,scale(t),top+346,GRID,1.2)
                g.txt(scale(t),top+375,str(t),19,DIM,'middle')
            g.line(scale(int(c)),top+32,scale(int(c)),top+346,GOLD,2.6,'stroke-dasharray="6 4"')
            g.txt(x0-22,top+375,'ns',18,DIM,'end')
            for j in range(16):
                z=timings[c,m,'0',str(j)]
                v=[float(z['ready_cycle']),int(z['selected_relative_ps'])/1000,int(z['accepted_relative_ps'])/1000,int(z['response_relative_ps'])/1000]
                x,s,u,e=map(scale,v)
                assert x0<=x<=s<=u<e<=x1
                yy=row_y(j)
                g.txt(x0-21,yy+6,j,17,DIM,'end')
                g.line(x,yy,s,yy,BLUE,2.7)
                if s<u:g.line(s,yy,u,yy,BAD,3.5)
                g.line(u,yy,e,yy,'#98ABA5',2.6)
                g.rect(x-5.3,yy-5.3,10.6,10.6,BLUE)
                g.dot(s,yy,TEAL,4.2,'stroke="white" stroke-width="1.2"')
                g.line(e,yy-5,e,yy+5,INK,3)
            s=float(a['first_selection_ns'])
            done=float(a['complete_ns'])
            g.txt(x0,top+420,f'首次获准 {s:g} ns',22,TEAL,weight=600)
            g.txt(x1,top+420,f'末笔响应 {done:g} ns',22,INK,'end',600)
    g.finish('蓝线表示等待获准，红线表示等待互连接受，灰线表示已接受并等待响应。两种计算时长分别定标。所有时间来自 gem5 事件。')
    return g


if __name__=='__main__':plot()
