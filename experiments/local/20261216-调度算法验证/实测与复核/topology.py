"""Editable path diagram for the measured topology and the separate issue control path."""
from graphics import *

def arrow(p,pts,color=blue,dashed=False):
    for (x1,y1),(x2,y2) in zip(pts,pts[1:]):
        p.line(x1,y1,x2,y2,color,3,'9 7' if dashed else '')
    x0,y0=pts[-2];x,y=pts[-1];u,v=x-x0,y-y0
    length=math.hypot(u,v);u/=length;v/=length
    p.poly([(x-u*12-v*7,y-v*12+u*7),(x,y),(x-u*12+v*7,y-v*12-u*7)],color,3)
def box(p,x,y,w,h,color):
    p.box(x,y,w,h,color,.055)
    p.lines.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="none" stroke="{color}" stroke-width="1.8"/>')
def path_diagram():
    p=Sheet(1720,1230,'实验平台    /    4 核 CPU + 2 台 NPU + ISP + Display',
        '调度器控制四路设备的新请求，CPU 直接经缓存访存',
        '实线表示请求路径，虚线表示控制信号。图中省略响应和重试的回路。DMA 设备拿到授权后，直接从各自端口向系统互连发出。')
    p.text(55,215,'CPU 路径',24,blue,weight=700)
    p.text(397,215,'私有一级缓存',21,ink,weight=700)
    p.text(687,215,'共享二级缓存路径',21,ink,weight=700)
    p.text(1120,215,'系统互连',21,ink,weight=700)
    p.text(1340,215,'单通道存储系统',21,ink,weight=700)
    for j in range(4):
        y=267+j*83
        box(p,55,y-29,275,60,blue)
        p.text(75,y+9,'CPU '+str(j),23,ink,weight=700)
        p.text(185,y+8,'依赖读' if j in (0,2) else '计算 ↔ 流式',20,ink)
        arrow(p,[(341,y),(384,y)])
        box(p,397,y-28,174,58,blue)
        p.line(483,y-28,483,y+30,blue,1.3)
        p.text(440,y+9,'L1I',22,blue,'middle',700)
        p.text(526,y+9,'L1D',22,blue,'middle',700)
        arrow(p,[(582,y),(668,y)])
    box(p,683,238,123,311,blue)
    p.text(745,378,'L2XBar',24,blue,'middle',700)
    p.text(745,415,'核间汇聚',21,ink,'middle')
    arrow(p,[(816,391),(859,391)])
    box(p,872,294,155,194,blue)
    p.text(949,340,'共享 L2',23,ink,'middle',700)
    for j in range(4):
        for k in range(5):p.box(894+23*k,365+j*22,20,16,blue,.24 if k!=j else .88)
    arrow(p,[(1037,391),(1086,391)])
    p.text(55,610,'四路设备的 DMA 端口',24,teal,weight=700)
    p.text(570,610,'仅控制首次发出，原有在途请求继续处理',20,soft)
    for j,(name,detail,flow) in enumerate([
        ('NPU 0','256 周期 / 块','读输入、写输出'),
        ('NPU 1','256 周期 / 块','读输入、写输出'),
        ('ISP','视频输入','写内存'),
        ('Display','视频输出','读内存')]):
        y=660+72*j
        box(p,55,y-26,372,52,teal)
        p.text(74,y+8,name,22,ink,weight=700)
        p.text(226,y+8,detail,20,ink)
        p.line(438,y,497,y,teal,2.8)
        box(p,497,y-20,83,40,teal)
        p.text(538,y+7,'DMA',19,teal,'middle',700)
        arrow(p,[(590,y),(1086,y)],teal)
        p.box(760,y-18,208,36,white)
        p.text(864,y+7,flow,19,teal,'middle')
        arrow(p,[(645,y+34),(538,y+34),(538,y+22)],ochre,True)
    p.line(645,694,645,923,ochre,2.6,'9 7')
    box(p,1100,238,154,665,gray)
    p.text(1177,530,'System',24,ink,'middle',700)
    p.text(1177,566,'XBar',24,ink,'middle',700)
    p.text(1177,616,'共享互连',21,soft,'middle')
    arrow(p,[(1265,566),(1312,566)],ink)
    box(p,1325,282,335,337,gray)
    p.text(1492,330,'MemCtrl',26,ink,'middle',700)
    p.text(1360,390,'读队列',20,ink)
    p.text(1360,452,'写队列',20,ink)
    for j in range(2):
        for k in range(5):
            p.box(1450+35*k,367+62*j,30,29,blue if j==0 else teal,.2+(.64 if k==0 else 0))
    p.line(1350,497,1635,497)
    p.text(1492,542,'安排 DRAM 服务',22,ink,'middle',700)
    p.text(1492,585,'记录来源、存储体和行状态',20,soft,'middle')
    arrow(p,[(1492,630),(1492,674)],ink)
    box(p,1325,688,335,215,gray)
    p.text(1492,730,'DDR3   /   512 MiB',24,ink,'middle',700)
    for r in (0,1):
        p.text(1345,786+r*51,'秩 '+str(r),19,soft)
        for b in range(8):
            p.box(1405+29*b,760+r*51,26,36,blue,.12+.12*(b%2))
            p.text(1418+29*b,784+r*51,str(b),17,ink,'middle')
    p.text(1492,885,'每个秩 8 个存储体',19,soft,'middle')
    # The issue budget chooses one client, then checks eligibility before grantDma.
    p.text(55,965,'设备发出控制',24,ochre,weight=700)
    p.text(1325,965,'在线可读的历史计数',22,ochre,weight=700)
    box(p,55,990,742,113,ochre)
    for x,title,label1 in [(172,'共享发出机会','取决于间隔'),(405,'视频优先仲裁','确定候选来源'),(657,'NPU 资格检查','向选中设备授权')]:
        p.text(x,1036,title,23,ink,'middle',700)
        p.text(x,1076,label1,20,soft,'middle')
    arrow(p,[(267,1049),(308,1049)],ochre)
    arrow(p,[(510,1049),(553,1049)],ochre)
    p.line(645,989,645,919,ochre,2.6,'9 7')
    p.text(673,951,'授权信号',19,ochre)
    box(p,887,990,335,113,ochre)
    p.text(1054,1036,'调度策略',23,ink,'middle',700)
    p.text(1054,1076,'调节间隔或暂停指定 NPU',19,soft,'middle')
    arrow(p,[(876,1048),(808,1048)],ochre,True)
    arrow(p,[(1311,1048),(1233,1048)],ochre,True)
    p.text(1325,1016,'CPU 提交数、L1D 读缺失等待',20,ink)
    p.text(1325,1053,'按来源、存储体统计的服务数',20,ink)
    p.text(1325,1090,'各方案只读预定的计数',19,soft)
    p.foot('CPU 与四路设备最终在系统互连和内存控制器相遇。发出间隔调节影响共同机会，单台暂停只检查获选的 NPU，视频仍可发出。',
           '图示为控制和请求的逻辑顺序。DMA 授权通过模拟器接口生效。四核分母、未来相位和事后最优选择只在离线评价时使用。')
    p.save('平台-调度位置和访存路径')
if __name__=='__main__':path_diagram()
