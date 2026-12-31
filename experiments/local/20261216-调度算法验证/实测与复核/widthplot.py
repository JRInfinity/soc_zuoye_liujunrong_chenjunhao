"""Represent actual width choices per input without pooling repeated triggers."""
from graphics import *
from width import INPUT

def figure():
    p=Sheet(1510,1325,'4.3D    /    功能补测    ·    4 种输入 × 5 个停止阈值',
         '同一个阈值在不同负载下会得到不同的采样时长',
         '每行显示一次 40 ms 实跑中有效窗在三个检查点结束的次数。左侧是各宽度所占比例，右侧给出原始次数和 CPU、NPU 结果。')
    rows=indexed(load(OUT/'43D/逐输入采样停止点.csv'),'condition','mode')
    earlier=indexed(load(OUT/'43C/逐例指标.csv'),'condition','mode')
    profile=indexed(load(OUT/'43C/探测开销与占比.csv'),'input','mode')
    hy={96:'h96',138:'he',320:'hybrid',346:'hl',1024:'h1024'}
    width=(20,50,100)
    colors=[blue,teal,ochre]
    p.text(55,215,'输入',22,ink,weight=700)
    p.text(254,215,'阈值',22,ink,'end',700)
    for j,(w,c) in enumerate(zip(width,colors)):
        x=320+146*j
        p.box(x,197,24,17,c)
        p.text(x+34,214,str(w)+' μs',21)
        p.text(892+104*j,215,str(w)+' μs',21,c,'end',700)
    p.text(1247,215,'低段',21,ink,'end',700)
    p.text(1444,215,'完成块数',21,ink,'end',700)
    for i,inp in enumerate(INPUT):
        p.line(55,239+247*i,1455,239+247*i)
        for j,(threshold,m) in enumerate(hy.items()):
            y=270+247*i+45*j
            if m=='hybrid':
                z=earlier[inp,m];counts=profile[inp,m]
                p.box(151,y-27,1304,38,'#ECF4F2')
            else:z=counts=rows[inp,m]
            if not j:p.text(55,y,inp,22,ink,weight=700)
            p.text(254,y,f'{threshold:,}',21,ink,'end',700 if m=='hybrid' else 400)
            total=int(counts['starts'])
            x=320
            for l,(w,col) in enumerate(zip(width,colors)):
                v=int(counts[f'w{w}'])
                dx=v*440/total
                if dx:p.box(x,y-15,dx,15,col)
                x+=dx
                p.text(892+l*104,y,str(v),21,ink if v else gray,'end',700 if v else 400)
            eq(x,760)
            p.text(1247,y,z['low'],21,rust if int(z['low'])>40 else ink,'end')
            p.text(1444,y,f"{int(z['tiles']):,}",21,ink,'end')
    p.foot('浅色行引用同一输入的原阈值 320。100 μs 为最晚检查点。各时长均另加 10 μs 过渡期，含过渡的暂停时间计入 40 ms。',
           'D5、D1 及 cA75、dS90 在补测前已有实跑记录。此处用于检查分支与阈值敏感性，不能用它们重新选参后声称通过独立验证。')
    p.save('43D-阈值和实际采样时长')
if __name__=='__main__':figure()
