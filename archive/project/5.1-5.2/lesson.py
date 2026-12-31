"""Classroom timing view drawn from the logged simulator callbacks, not an ideal service curve."""
from charts import start,txt,box,end,B
from native_support import table
def lesson():
    source=B/'runs/e75O-fixed28-smoke/attempt-01/simulation.log'
    events=[]
    for line_no,line in enumerate(source.read_text(encoding='utf-8').splitlines(),1):
        parts=line.split()
        if not parts or parts[0] not in ('NPU_REQUEST','NPU_TILE','NPU_RELEASE'):continue
        d=dict(v.split('=',1) for v in parts[1:] if '=' in v)
        if d.get('source')!='system.npu0' or d.get('tile')!='8':continue
        if parts[0]=='NPU_REQUEST' and d['id']!='193':continue
        e=dict(log_line=line_no,ordinal=d['sequence'],tick_ps=d['tick'],event=d.get('event','release'))
        e.update({k:d.get(k,'') for k in ('source','tile','slot','id','kind','line','addr','bytes','attempts','inflight','retained','issued','responses')})
        events.append(e)
    order=['compute_start','compute_done','grant','attempt','rejected','retry','attempt','accepted','response','release']
    assert ['input_ready']+order[:-1]+['write_done','release']==[x['event'] for x in events]
    assert events[-1]['issued']==events[-1]['responses']=='16'
    t=[int(e['tick_ps']) for e in events]; assert t==sorted(t)
    assert t[-2]==t[-1]
    for tick,e in zip(t,events):
        assert (tick-t[1])%1000==0
        e['ns_since_start']=(tick-t[1])//1000
    table(B/'trace_example.csv',events)
    events=[e for e in events if e['event'] not in ('input_ready','write_done')]
    x=[e['ns_since_start'] for e in events]
    parts=start(1440,788)
    parts.extend([txt(48,54,'5.1   /   DMA 时序实测    ·    O 布局    ·    28 周期    ·    预热片段',17,'#087467',700),
     txt(48,103,'同一笔写请求，为什么有两次尝试，却只用一次授权？',32,weight=700),
     txt(48,143,'NPU0  ·  块 8  ·  输出行 13  ·  请求 193  ·  64 B。下列时刻均取自仿真事件日志。',18),
     txt(48,201,'从计算开始到释放输出槽',19,weight=700),
     txt(1378,201,'相对计算开始（ns）',15,'#425967',400,'end')])
    def pos(i):return 60+1300*x[i]/x[-1]
    for i,j,color,label in [(0,1,'#116e64','计算'),(1,2,'#34638b','本地就绪至获得授权'),(2,9,'#b15938','')]:
        parts.append(box(pos(i),228,pos(j)-pos(i),58,color))
        if label:parts.append(txt((pos(i)+pos(j))/2,265,f'{label} {x[j]-x[i]:,} ns',17,'#fff',600,'middle'))
    for i in (0,1,2,9):parts.append(txt(pos(i),315,f'{x[i]:,}',16,a='middle'))
    parts.extend([txt(48,365,'放大最后 '+str(x[-1]-x[2])+' ns',19,weight=700),txt(1378,365,'从左到右依事件先后排列，卡片宽度不代表时长',15,'#425967',400,'end')])
    for j,(a,b,title,desc) in enumerate([(2,4,'获准与首次尝试','被拒，原包留存'),(5,7,'重试与总线接受','原包重发，进入在途'),(8,8,'收到写响应','这一行完成'),(9,9,'16 笔写响应到齐','块完成，槽 0 释放')]):
        u=50+j*340
        parts.extend([box(u,394,313,180,'#e6f2ee' if j in (1,3) else '#edf0f5',10),
           txt(u+20,430,'+'+str(x[a]-x[2])+' ns',23,'#126458',700),
           txt(u+20,470,title,20,weight=600),txt(u+20,504,desc,17),
           txt(u+20,547,'事件序号 '+events[a]['ordinal']+('–'+events[b]['ordinal'] if a!=b else ''),15,'#4c6572')])
    parts.extend([box(50,605,1331,1,'#bed1d0'),
        txt(50,650,'授权到接受 '+str(x[7]-x[2])+' ns　　接受到响应 '+str(x[8]-x[7])+' ns　　该笔响应到整块释放 '+str(x[9]-x[8])+' ns',20,weight=700),
        txt(50,698,'等待授权也包含前面各行的传输与本地资格限制。写响应只能证明设备收到回调，不能据此确定 DRAM 写总线的结束时刻。',17),
        txt(50,748,'来源  ·  e75O-fixed28-smoke / attempt-01 / simulation.log     逐事件位置与绝对 tick 见 trace_example.csv',16,'#506878')])
    end(parts,'trace_example.svg')
    print('PASS | 12 callbacks including input_ready and write_done; 10 highlighted event lines',[r['log_line'] for r in events])
if __name__=='__main__':lesson()
