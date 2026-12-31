"""A per-core progress comparison and one matched controller decomposition."""
from auditlib import read,eq
from figures import Graph,BLUE,TEAL,INK,DIM,GRID,GOLD


def plot():
    cpus=read('dram_core_changes.csv')
    pair,=[r for r in read('dram_c2_deltas.csv') if r['c1']=='hold-f90-c256-s2-rt-confirm1']
    assert len(cpus)==80
    view=Graph('02B-执行进度与分来源带宽','NPU 多完成了分块，整个通道的读带宽仍可能下降',
               '将单段确认 C1 改为连续两段确认 C2。左图对照全部 20 组条件下的四颗 CPU，右图拆解其中一次同输入配对。',w=1760,h=1020)
    view.txt(68,207,'CPU 提交的指令与下游读流量',29,weight=700)
    view.txt(876,207,'90 Hz · 种子 2 · 视频优先 RT',29,weight=700)
    view.txt(68,262,'读流量降幅（%）',22,DIM)
    view.txt(876,262,'各来源带宽变化（MB/s）',22,DIM)
    def x(q):return 158+243*q
    def y(q):return 793-243*q
    for n in (0,.5,1,1.5,2):
        view.line(x(n),y(0),x(n),y(2))
        view.line(x(0),y(n),x(2),y(n))
        view.txt(x(n),y(0)+32,format(n,'.1f'),19,DIM,'middle')
        view.txt(x(0)-17,y(n)+7,format(n,'.1f'),19,DIM,'end')
    view.line(x(0),y(0),x(2),y(2),'#8299A3',2.4,'stroke-dasharray="5 6"')
    for row in cpus:
        a,b=-float(row['inst_change_pct']),-float(row['read_change_pct'])
        assert 0<a<2 and 0<b<2
        if row['program']=='streaming':
            view.dot(x(a),y(b),BLUE,5.5,'opacity="0.72"')
        else:
            assert row['program']=='pointer_chase'
            view.rect(x(a)-4.8,y(b)-4.8,9.6,9.6,TEAL,'opacity="0.7"')
    view.rect(193,353,12,12,TEAL)
    view.txt(220,366,'指针追逐',21)
    view.dot(199,400,BLUE,6.5)
    view.txt(220,406,'流式读写',21)
    view.line(190,440,212,440,'#8299A3',2.4,'stroke-dasharray="5 6"')
    view.txt(220,447,'两者降幅相同',21)
    view.txt(397,876,'提交指令数降幅（%）',22,DIM,'middle')
    view.line(792,172,792,879)
    scale=3.32
    zero=1238
    view.line(zero,299,zero,788,'#99AFB4',1.6)
    items=[('四核数据读','cpu_read',BLUE),('两台 NPU 读','npu_read',TEAL),('Display 读','display_read',TEAL),
           ('读合计','read_total',INK),('缓存写回','wb_write',BLUE),('两台 NPU 写','npu_write',TEAL),
           ('ISP 写','isp_write',TEAL),('写合计','write_total',INK)]
    def value(code):return float(pair[code+'_delta_MBps'])
    for code,names in [('read_total',('cpu_read','npu_read','display_read')),('write_total',('wb_write','npu_write','isp_write'))]:
        eq(value(code),sum(value(k) for k in names))
    for j,(name,k,color) in enumerate(items):
        amount=value(k)
        row_y=330+58*j+(32 if j>=4 else 0)
        wt=700 if k.endswith('total') else 400
        view.txt(876,row_y+7,name,22,INK,weight=wt)
        view.rect(zero+min(0,amount*scale),row_y-10,abs(amount)*scale,20,color)
        label=f'{amount:+.3f}' if amount else '0'
        view.txt(1702,row_y+7,label,21,INK,'end',wt)
        if j==3:view.line(876,row_y+43,1694,row_y+43)
    view.txt(876,842,'两台 NPU 多完成 '+format(round(float(pair['npu_tiles_delta'])),',')+' 块。四核少读的总量',24,weight=600)
    view.txt(876,883,'超过两台 NPU 新增的读量。写方向则是净增加。',24,weight=600)
    view.finish('左图的 80 个点中有重叠。降幅以 C1 为分母。右图以 C2 减 C1，按 34 ms 中控制器已安排的字节计算。共享缓存写回单独列示。')


if __name__=='__main__':plot()
