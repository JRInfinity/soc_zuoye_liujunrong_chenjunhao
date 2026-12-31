"""Show the time slots containing the loss events and their actual 64B fragment counts."""
from figures import Graph,INK,BLUE,TEAL,GOLD,SOFT,DIM,GRID,BAD
from auditlib import read,keyed
from deadline_audit import NAME


def plot():
    logs=read('s3b_missed_deadlines.csv')
    inp=keyed('s3b_inputs.csv',('source_case','control'))
    g=Graph('03C-相同机会下的显示欠载','同样多的发出机会，重排后有四行没能按时显示',
        '75 Hz，原相位，G 仲裁。两次各有 991,973 个发出机会，间隔为 44 周期的时段均有 54 个。红点代表 Display 行截止时刻。',w=1650,h=1060)
    x=lambda ms:251+ms*38.5
    for i in (0,5,10,15,20,25,30,34):
        g.line(x(i),190,x(i),506,GRID)
        g.txt(x(i),540,i,19,DIM,'middle')
    g.txt(67,179,'间隔（周期）',21,INK,weight=600)
    for row,(mode,name,col) in enumerate((('self','原序',BLUE),('shuffle','重排',TEAL))):
        p=list(map(int,inp[NAME,mode]['permuted'].split('|')))
        assert min(p)>=24 and max(p)==44
        y=lambda v:308+180*row-(v-24)*5
        g.txt(68,y(34)+7,name,25,col,weight=600)
        for v in (24,32,44):
            g.line(x(0),y(v),x(34),y(v),GRID,1)
            g.txt(227,y(v)+6,v,19,DIM,'end')
        steps=[]
        for j,k in enumerate(p):
            steps.extend([(x(j/10),y(k)),(x((j+1)/10),y(k))])
        g.path(steps,col,2.6)
        if mode=='shuffle':
            for log in logs:
                t=float(log['deadline_us'])/1000
                assert p[int(log['slice'])-1]==44
                g.line(x(t),y(44)-23,x(t),y(44),BAD,2)
                g.dot(x(t),y(44),BAD,6)
                g.txt(x(t),y(44)-30,f'{t:.3f}',19,BAD,'middle',600)
    g.txt(67,540,'计量时间（ms）',20,DIM)
    g.line(65,568,1584,568)
    g.txt(67,615,'每行需要 90 笔读响应。下方只画到期时缺少的部分。',23,INK,weight=600)
    for x0,label,c in ((925,'已获准，未收到响应',GOLD),(1320,'尚未获准',BAD)):
        g.rect(x0,596,25,20,c)
        g.txt(x0+36,613,label,21,INK)
    for a,name in ((108,'行号'),(320,'上段 → 本段间隔'),(568,'本段已过时间'),(785,'已返回笔数'),(1120,'到期时还差的读请求（笔）')):
        g.txt(a,681,name,21,DIM,'middle')
    for i,q in enumerate(logs):
        h=729+i*64
        if not i%2:g.rect(65,h-30,1518,60,SOFT)
        g.txt(108,h+8,q['line'],22,INK,'middle',600)
        g.txt(320,h+8,q['shuffle_previous']+' → '+q['shuffle_period']+' 周期',21,INK,'middle')
        g.txt(568,h+8,f"{float(q['elapsed_in_slice_us']):.3f} μs",21,INK,'middle')
        g.txt(785,h+8,str(int(q['responded_B'])//64)+' / 90',22,INK,'middle')
        left=928
        for k,c in (('granted_no_response',GOLD),('not_granted',BAD)):
            width=75*int(q[k])
            if width:
                g.rect(left,h-17,width,34,c)
                g.txt(left+width/2,h+7,q[k],21,'#FFFFFF','middle',600)
                left+=width
        g.txt(left+15,h+7,'缺 '+q['missing_fragments']+' 笔',20,INK)
    g.finish('每笔 64 B。获准代表调度器选中了该请求。缺少响应的原因可能在受理、重试或下游服务中，行级日志不能再细分。这条回放未通过视频门槛。')


if __name__=='__main__':plot()
