"""System data and issue-control paths, matching system.py port connections."""
from figures import Graph,INK,BLUE,TEAL,GOLD,GRID,PAPER,DIM,SOFT

def architecture():
    v=Graph("00-调度器位置","调度器决定哪台设备可以发出下一笔 DMA",
            "四核的读缺失等待影响发出间隔。CPU 访问经缓存进入共享互连，四个 DMA 源通过各自的端口进入同一互连。",h=942)
    v.d.append('<defs>'+''.join(
        f'<marker id="{k}" viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="14" markerHeight="14" orient="auto"><path d="M0 0L10 5L0 10Z" fill="{c}"/></marker>'
        for k,c in (("dataArrow",BLUE),("ctrlArrow",TEAL)))+'</defs>')
    def arrow(points,control=False):
        v.path(points,TEAL if control else BLUE,3.5,
               'stroke-dasharray="9 6" marker-end="url(#ctrlArrow)"' if control else 'marker-end="url(#dataArrow)"')
    def block(x,y,w,h,title,text,col=BLUE,bg='#EEF4FB'):
        v.rect(x,y,w,h,bg)
        v.rect(x,y,5,h,col)
        v.txt(x+w/2,y+h/2-5,title,26,col,'middle',700)
        v.txt(x+w/2,y+h/2+29,text,20,INK,'middle')
    arrow([(70,176),(137,176)])
    v.txt(156,183,'访存请求',21)
    arrow([(332,176),(399,176)],True)
    v.txt(419,183,'采样、反馈与授权',21)
    v.txt(1532,183,'为便于阅读，省略反向应答连线',20,DIM,'end')
    # CPU path, all requests enter the main crossbar through the last-level cache.
    block(68,222,255,108,'CPU 0 至 3','RISC-V O3 · 1 GHz')
    block(395,222,253,108,'各核私有 L1','指令 16 / 数据 64 KiB')
    block(734,222,275,108,'共享 L2','256 KiB · 8 路')
    arrow([(323,276),(395,276)])
    arrow([(648,276),(734,276)])
    arrow([(1009,276),(1078,276)])
    # Control path lives in front of the DMA ports.
    block(68,399,344,113,'CPU 等待反馈','四核最大等待比，每 100 μs',TEAL,'#E4F4EF')
    arrow([(520,330),(520,362),(240,362),(240,399)],True)
    block(68,585,344,170,'DMA 发出控制器','NpuDmaBudget',TEAL,'#E4F4EF')
    v.txt(240,735,'RT、S 或 G 选择一个设备',20,DIM,'middle')
    arrow([(240,512),(240,585)],True)
    v.txt(262,556,'更新周期',19,TEAL)
    for j,(name,caption) in enumerate((('NPU 0','矩阵输入读，结果分行写'),('NPU 1','矩阵输入读，结果分行写'),
                                         ('ISP','每行写 5,760 B'),('Display','每行读 5,760 B'))):
        y=382+j*117
        block(619,y,379,96,name,caption)
        sy=609+40*j
        busx=463+j*30
        arrow([(412,sy),(busx,sy),(busx,y+48),(619,y+48)],True)
        arrow([(998,y+48),(1078,y+48)])
    v.rect(1078,222,165,607,'#E9F0F3')
    for j,txt in enumerate(('共享互连','SystemXBar','16 B 宽')):
        v.txt(1161,489+38*j,txt,24 if j==0 else 20,INK if j==0 else DIM,'middle',700 if j==0 else 400)
    block(1304,371,229,107,'内存控制器','MemCtrl')
    arrow([(1243,425),(1304,425)])
    block(1304,576,229,109,'单通道 DRAM','DDR3-1600')
    arrow([(1418,478),(1418,576)])
    v.finish("每次授权可新发 1 笔 64 B 请求。拒收后保留原包等待重试。带宽、延迟和队列占用由互连与 DRAM 在运行中共同决定。")

if __name__=='__main__':architecture()
