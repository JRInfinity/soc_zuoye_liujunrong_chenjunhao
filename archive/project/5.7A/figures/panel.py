"""Small, dependency-free SVG figures for the F40 next-window experiment."""
from html import escape
import math

INK = '#172e3c'
GRAY = '#51646e'
SOFT = '#dae2e1'
TEAL = '#007a78'
RED = '#bc4425'
PAPER = '#f6f6f1'
PALE = '#eaf3f0'
NAMES = dict(CHASE='指针追逐', LIGHT='少量运算', HEAVY='大量运算', STREAM='连续读写', PHASE='计算与访存交替')
FONT = 'Noto Sans CJK SC,Microsoft YaHei,PingFang SC,Source Han Sans SC,Arial,sans-serif'


class Canvas:
    def __init__(self,w,h,title,description):
        self.w=w
        self.h=h
        self.lines=[
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-labelledby="title desc">',
            f'<title id="title">{escape(title)}</title><desc id="desc">{escape(description)}</desc>',
            f'<g font-family="{FONT}" style="font-variant-numeric:tabular-nums">',
        ]
        self.rect(0,0,w,h,PAPER)

    def txt(self,x,y,s,size=17,color=INK,weight=400,anchor='start'):
        self.lines.append(f'<text x="{x:.2f}" y="{y:.2f}" fill="{color}" font-size="{size}" font-weight="{weight}" text-anchor="{anchor}">{escape(str(s))}</text>')

    def rect(self,x,y,w,h,fill,r=0):
        self.lines.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" rx="{r}" fill="{fill}"/>')

    def line(self,x1,y1,x2,y2,stroke=SOFT,sw=1,dash=False):
        attr = ' stroke-dasharray="5 4"' if dash else ''
        self.lines.append(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{stroke}" stroke-width="{sw}"{attr}/>')

    def dot(self,x,y,r,color,alpha=1,info=None):
        desc = f'<title>{escape(str(info))}</title>' if info else ''
        self.lines.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="{color}" fill-opacity="{alpha}">{desc}</circle>')

    def finish(self):
        return '\n'.join(self.lines + ['</g>', '</svg>', ''])

    def header(self,no,title,subtitle):
        self.rect(48,39,5,32,TEAL)
        self.txt(69,61,'SOC  5.7A    /    F40',17,TEAL,700)
        self.txt(self.w-48,61,f'{no}    /    02',17,GRAY,600,'end')
        self.txt(48,118,title,36,INK,700)
        self.txt(49,157,subtitle,19,GRAY)


def nice_limit(v):
    # A common physical axis for every panel. Keep extreme observations in view.
    if v <= 0:
        return 1.0
    p = 10 ** math.floor(math.log10(v))
    return math.ceil(2*v/p)*p/2


def pct(n,d):
    return f'{100*n/d:.1f}%' if d else 'NA'


def risk_svg(briefs):
    title='Bank 重合度高时，下一窗有多常掉速？'
    desc='按十个 F40 输入分别列出下一窗低速和新低速的事件数、机会数与比例。低速指任一核低于同期无 DMA 基准的 90%。'
    a=Canvas(1460,1020,title,desc)
    a.header('01',title,'每个输入有 395 次前瞻机会。只在当前 P > 0.85 时观察下一窗，任一核 IPC 低于同期 U 的 90% 记为低速。')
    a.rect(42,193,1376,655,'#ffffff',10)
    a.txt(64,230,'CPU0 程序',17,GRAY,600)
    a.txt(282,230,'布局',17,GRAY,600)
    a.txt(400,230,'高 P 窗数',17,GRAY,600,'end')
    a.txt(446,230,'下一窗低速',19,TEAL,700)
    a.txt(892,230,'当前四核均达标，下一窗新低速',19,RED,700)
    risks = [r['events_'+k]/r['n_'+k] for r in briefs for k in ('any','new') if r['n_'+k]]
    max_pct = min(100, max(10, int(math.ceil(max(risks, default=0)*10))*10))
    for x in (446,892):
        for i in range(3):
            xx=x+110*i
            a.txt(xx,260,f'{max_pct*i//2}%',13,GRAY,500,'middle')
            a.line(xx,272,xx,827,SOFT,1,True)
    a.line(60,272,1400,272)
    for no,r in enumerate(briefs):
        y=300+55*no
        program,layout=r['case'].split('-')[:2] if r['case'].split('-')[0] in NAMES else (list(NAMES)[no//2], ('H0','H1')[no%2])
        if no%2==0:
            if no:
                a.line(60,y-28,1400,y-28)
            a.txt(65,y+13,program,21,INK,700)
            a.txt(65,y+40,NAMES[program],16,GRAY)
        a.txt(287,y+6,layout,17,INK,600)
        a.txt(388,y+6,r['high_p'],17,INK,500,'end')
        for x,k,col in ((446,'any',TEAL),(892,'new',RED)):
            n,d=r['events_'+k],r['n_'+k]
            a.line(x,y,x+220,y,'#e7eeec',5)
            if d:
                xx=x+220*n*100/(d*max_pct)
                a.line(x,y,xx,y,col,6)
                a.dot(xx,y,5,col)
            a.txt(x+315,y+6,pct(n,d),18,col,700,'end')
            a.txt(x+418,y+6,f'{n} / {d}',17,GRAY,400,'end')
    a.txt(49,890,'如何读图',18,INK,700)
    a.txt(49,922,'每栏右侧为事件数 / 可用机会。新低速栏先剔除当前已低速的窗，因此两栏分母通常不同。没有机会时显示 NA。',17,GRAY)
    a.txt(49,954,'P 来自刚结束的五窗累计服务分布。相邻样本共享四个历史窗，不能按独立重复解释。F40 在这 40 ms 内始终采用固定 40 周期间隔。',17,GRAY)
    a.txt(49,990,'数据来源    windows.csv.gz    /    case_risk.csv',15,TEAL,500)
    return a.finish()


def signals_svg(rows):
    title='核 0 的读服务强度和等待比能否区分新低速？'
    desc='每点为一个高 P、当前四核均达标、核 0 的 M 和 S 都有样本的 F40 窗口。横轴为 M0，纵轴为 S0，橙色点为下一窗出现低速。'
    a=Canvas(1530,1060,title,desc)
    a.header('02',title,'仅取 P > 0.85 且当前四核均达标的 F40 窗。每点按当前 M0、S0 定位，按下一窗四核表现着色。所有小图坐标统一。')
    a.dot(58,200,5,TEAL)
    a.txt(73,206,'下一窗四核均达标',17,INK)
    a.dot(277,200,5,RED)
    a.txt(292,206,'下一窗至少一核低速',17,INK)
    a.line(537,200,586,200,GRAY,1.5,True)
    a.txt(596,206,'S0 = 1.12',17,INK)
    a.txt(1480,206,'纵轴 S0   /   横轴 M0',17,GRAY,500,'end')
    wanted=[r for r in rows if r['high_p'] and r['mask']==0]
    pts=[r for r in wanted if r['common']]
    xmax=nice_limit(max((float(r['M0']) for r in pts), default=1.0))
    ymax=nice_limit(max([1.25]+[float(r['S0']) for r in pts]))
    for j,lay in enumerate(('H0','H1')):
        y=248+329*j
        a.rect(43,y,1444,313,'#ffffff',10)
        for i,name in enumerate(NAMES):
            x=100+i*288
            yo=y+40
            w,h=209,164
            group=[r for r in wanted if r['program']==name and r['layout']==lay]
            ps=[r for r in group if r['common']]
            events=sum(r['next_mask']>0 for r in ps)
            a.txt(x+w/2,y+26,f'{name}  ·  {lay}',18,INK,700,'middle')
            for z in (0,0.5,1):
                yy=yo+h*(1-z)
                xx=x+w*z
                a.line(x,yy,x+w,yy)
                a.line(xx,yo,xx,yo+h)
                a.txt(x-7,yy+4,f'{ymax*z:g}',13,GRAY,400,'end')
                a.txt(xx,yo+h+20,f'{xmax*z:g}',13,GRAY,400,'middle')
            yref=yo+h*(1-1.12/ymax)
            a.line(x,yref,x+w,yref,GRAY,1.1,True)
            for r in sorted(ps,key=lambda r: r['next_mask']>0):
                event=r['next_mask']>0
                dx=x+w*float(r['M0'])/xmax
                dy=yo+h*(1-float(r['S0'])/ymax)
                tip=f"k={r['slice']} · M0={float(r['M0']):.4f} · S0={float(r['S0']):.4f} · 下一窗掩码 {r['next_mask']:x}"
                a.dot(dx,dy,3.0 if event else 2.2,RED if event else TEAL,0.83 if event else 0.37,tip)
            if not ps:
                a.rect(x+20,yo+63,w-40,35,PAPER,5)
                a.txt(x+w/2,yo+87,'无共同有效样本',16,GRAY,500,'middle')
            a.txt(x+w/2,yo+h+55,f'新低速 {events} / {len(ps)}',17,RED if events else INK,600,'middle')
            a.txt(x+w/2,yo+h+82,f'缺样 {len(group)-len(ps)} 窗',15,GRAY,400,'middle')
    a.txt(46,935,'M0 是核 0 每千条提交指令对应的 DRAM 数据读服务数。S0 是该窗已入账 L1D 读目标的平均等待与独立校准均值之比。',17,INK)
    a.txt(46,969,'核 0 的提交数为零或读目标少于 32 个时，缺样窗不参与作图。橙色点最后绘制，可能覆盖重合点。虚线只标注参考值，不参与 F40 控制。',17,GRAY)
    a.txt(46,1015,'数据来源    pairs.csv.gz    /    risk_strata.csv    ·    新低速指当前四核达标且下一窗有任一核未达标',15,TEAL,500)
    return a.finish()
