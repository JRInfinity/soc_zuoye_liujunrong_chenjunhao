"""Dependency-free data graphics. Discrete cells and measured per-window event bars."""
from pathlib import Path
import csv,html,collections,json
from html import escape
B=Path(__file__).resolve().parent
def read(p):
    with open(B/p,encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def start(w,h):
    return [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}"><rect width="100%" height="100%" fill="#f9faf7"/><style>text{{font-family:"Microsoft YaHei","Noto Sans CJK SC",Arial,sans-serif;font-variant-numeric:tabular-nums}}</style>']
def txt(x,y,s,size=16,c='#142d3d',weight=400,a='start'):
    return f'<text x="{x}" y="{y}" fill="{c}" font-size="{size}" text-anchor="{a}" font-weight="{weight}">{escape(str(s))}</text>'
def box(x,y,w,h,c,r=0):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{c}"/>'
def end(parts,name):
    (B/name).write_text('\n'.join(parts+['</svg>'])+'\n',encoding='utf-8')
def grid(rows):
    pts={(r['input'],r['mode']):r for r in rows if r['kind']=='main' and r['mode']!='cpu-only'}
    inp=['e75O','e75SDn','e75HDn','e75HDs','e75OS100','e75OS500']
    labels=['O · 异步 500','SDn · 异步 500','HDn · 异步 500','HDs · 异步 500','O · 同步 100','O · 同步 500']
    cols=[f'fixed{x}' for x in (24,26,28,32,34,36,40,42,44)]+['one0','one1','alt']
    out=start(1440,744)
    out += [txt(38,47,'5.2    |    75 Hz 主测',17,'#087467',700),txt(38,92,'六种输入下的低段数与双 NPU 完成量',32,weight=700),
            txt(38,126,'上行是低段数（共 400 段），下行是 40 ms 内两台 NPU 合计完成块数。灰色格未设此条件。',17),
            txt(38,176,'输入 · 间隔 (μs)',15,weight=700),txt(221,155,'固定发出间隔（周期）',14,'#537080'),txt(1102,155,'固定 40 周期，每 20 μs 挡 4 μs',14,'#537080')]
    for j,col in enumerate(cols):
        x=218+j*97
        out.append(txt(x+46,183,{'one0':'挡 0','one1':'挡 1','alt':'轮换'}.get(col,col[5:]),16,weight=700,a='middle'))
    for i,k in enumerate(inp):
        y=198+i*74
        out.append(txt(38,y+40,labels[i],17,weight=600))
        for j,col in enumerate(cols):
            x=218+j*97
            r=pts.get((k,col))
            if not r:
                out.extend([box(x,y,91,67,'#edf0ee',6),txt(x+46,y+40,'—',18,'#9aa9a9',a='middle')])
                continue
            ok=r['pass40']=='1'
            weak=r['pass_unlimited']=='1'
            color='#c9ebdf' if ok else '#f9e5ba' if weak else '#f7cfc5'
            fg='#074b44' if ok else '#805211' if weak else '#8b3526'
            out.extend([box(x,y,91,67,color,6),txt(x+46,y+30,r['low_slices'],23,fg,700,'middle'),
                        txt(x+46,y+54,format(int(r['tiles']),','),15,'#203746',400,'middle')])
    for x,color,cap in [(38,'#c9ebdf','联合通过'),(215,'#f9e5ba','仅低段数超过 40'),(480,'#f7cfc5','整窗 CPU 或视频未达标')]:
        out.extend([box(x,665,22,22,color,4),txt(x+34,682,cap,16,weight=600)])
    out.append(txt(38,720,'每段 100 μs，任一核相对配对基准低于 90% 记一次。联合门槛还要求四核整窗分别 ≥90%，ISP 与 Display 零行损失。',16))
    end(out,'coverage.svg')
def interface():
    f=read('interface.csv')
    a=read('analysis/e75O-force/attempt-01/paired_100us.csv')
    assert len(a)==400
    out=start(1400,762)
    out.extend([txt(38,45,'5.1    |    O 异步 500 μs   ·   75 Hz',17,'#087467',700),
        txt(38,91,'切换发出间隔与单台资格后的实际进度',32,weight=700),
        txt(38,125,'每根柱对应 100 μs。上方是实测完成块数，下方色条标出各核相对基准低于 90% 的时段。',17)])
    x0=145;scale=3
    for j,r in enumerate(f):
        x=x0+int(r['begin_us'])*.03
        w=(int(r['end_us'])-int(r['begin_us']))*.03
        desc={'0':'开放','1':'挡 0','2':'挡 1'}[r['mask']]
        out.extend([box(x,150,w-1,40,'#dfe8e8' if j%2==0 else '#e9edef'),txt(x+w/2,177,r['period']+' · '+desc,17,weight=600,a='middle')])
    ymax=max(int(r['npu'+str(i)]) for i in (0,1) for r in a)
    for i in (0,1):
        top=210+i*145
        out.extend([txt(37,top+48,f'NPU {i}',20,weight=700),txt(37,top+76,'块 / 100 μs',14),
                    box(x0,top,1200,122,'#eff2f0'),txt(x0-10,top+8,ymax,12,a='end'),txt(x0-10,top+122,0,12,a='end')])
        for j,r in enumerate(a):
            h=122*int(r[f'npu{i}'])/ymax
            out.append(box(x0+j*3,top+122-h,2.8,h,['#237c76','#39659f'][i]))
    for i in range(4):
        y=516+i*34
        out.extend([txt(38,y+19,'CPU '+str(i),16,weight=600),box(x0,y,1200,24,'#e5ebe9')])
        for j,r in enumerate(a):
            if int(r['mask'],16)&(1<<i):out.append(box(x0+3*j,y,3,24,'#c54830'))
    for j in range(9):
        x=x0+150*j
        out.extend([box(x,192,1,464,'#b7c5c6'),txt(x,681,str(j*5),15,a='middle')])
    out.extend([txt(1346,709,'ROI 时间 (ms)',16,a='end'),txt(38,733,'“挡 0 / 1” 只禁止指定 NPU 的新授权，保留包重试和响应继续。间隔单位为 1 GHz 周期。',16)])
    end(out,'interface.svg')
if __name__=='__main__':
    grid(read('summary.csv'));interface()
