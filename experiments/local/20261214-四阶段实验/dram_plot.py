"""Observed controller traffic and per-CPU shortfalls under four matched cadence controls."""
from auditlib import keyed
from figures import Graph,INK,DIM,BLUE,TEAL,GOLD,GRID


def plot():
    rates=keyed('dram_group_rates.csv',('group','mode','source'))
    cpu=keyed('dram_low_summary.csv',('group','mode'))
    names=[('confirm1','C1 单段确认'),('fixed36','固定 36'),('confirm2','C2 双段确认'),('fixed24','固定 24')]
    rows=[('仅 CPU',rates['unseen','confirm1','matched_base'])]
    for m,label in names:
        dx=rates['unseen',m,'matched_base']
        for k in ('read_GBps','write_GBps','queue_ns','write_retry'):
            assert dx[k]==rows[0][1][k]
        rows.append((label,rates['unseen',m,'mixed']))
    assert all(r['n']=='12' for label,r in rows)
    v=Graph('02D-控制器流量与逐核低段','发出间隔缩短时，写流量和各核的短时减速都要看',
            '12 组留出输入，四核与两台 NPU 并行，ISP 持续写，Display 持续读。每种控制合计 408 ms，CPU 单跑按相同输入配对。',w=1720,h=1090)
    v.txt(68,194,'内存控制器安排的流量',28,weight=700)
    for x,col,desc in [(658,BLUE,'读'),(768,TEAL,'写')]:
        v.rect(x,176,29,18,col)
        v.txt(x+41,193,desc,21)
    v.txt(68,249,'控制',21,DIM)
    v.txt(282,249,'读与写（GB/s）',21,DIM)
    v.txt(1095,249,'合计（GB/s）',21,DIM,'end')
    v.txt(1380,249,'读排队（ns / 笔）',21,DIM,'end')
    v.txt(1650,249,'写拒收（次）',21,DIM,'end')
    v.line(68,265,1651,265)
    for j,(lab,r) in enumerate(rows):
        y=304+j*54
        v.txt(68,y+7,lab,23,weight=600)
        left=282
        for col,f in [(BLUE,'read_GBps'),(TEAL,'write_GBps')]:
            a=float(r[f])
            w=105*a
            assert w>75 and left+w<970
            v.rect(left,y-17,w,34,col)
            v.txt(left+w/2,y+7,f'{a:.3f}',20,'#FFFFFF','middle',600)
            left+=w
        v.txt(1095,y+7,format(float(r['sum_GBps']),'.3f'),23,INK,'end')
        v.txt(1380,y+7,format(float(r['queue_ns']),'.2f'),23,INK,'end')
        v.txt(1650,y+7,format(int(r['write_retry']),','),23,INK,'end')
    v.line(68,567,1651,567)
    v.txt(68,628,'同一批运行中，IPC 低于各自单跑 90% 的 100 μs 段数',28,weight=700)
    v.txt(1650,628,'每种控制共 4,080 段',22,DIM,'end')
    v.txt(68,686,'控制',21,DIM)
    for i,name in enumerate(['追逐','流式','追逐','流式']):
        x=282+i*274
        v.txt(x,686,f'CPU {i}   {name}',22,DIM)
    v.txt(1651,686,'至少一核低于 90%',22,DIM,'end')
    v.line(68,703,1651,703)
    for j,(m,lab) in enumerate(names):
        rec=cpu['unseen',m]
        n=int(rec['segments'])
        assert n==4080 and int(rec['low_slices'])==int(rows[j+1][1]['low_slices'])
        y=747+j*60
        v.txt(68,y+7,lab,23,weight=600)
        for i in range(4):
            x=282+i*274
            amount=int(rec[f'cpu{i}_low'])
            assert 0<=amount<=1200
            v.rect(x,y-10,145,20,'#EAF0F2')
            v.rect(x,y-10,145*amount/1200,20,GOLD)
            v.txt(x+232,y+7,f'{amount:,}',22,INK,'end')
        q=int(rec['low_slices'])
        v.txt(1515,y+7,f'{q:,}',23,INK,'end',600)
        v.txt(1651,y+7,f'{q/n:.2%}',23,INK,'end',600)
    v.txt(68,983,'四个核的横条采用同一刻度，上限为 1,200 段。同一段若有多核低于 90%，最右列只统计一次。',21,DIM)
    v.finish('带宽取累计预约字节除以总时长，读排队按突发数加权。拒收是控制器入口返回失败的次数，同一请求可能被多次拒收。')


if __name__=='__main__':plot()
