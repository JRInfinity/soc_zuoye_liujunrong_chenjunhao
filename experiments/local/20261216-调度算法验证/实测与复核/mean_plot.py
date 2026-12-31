"""Per-core vs combined progress, for one measured input. Bottom panel uses all unique scored executions."""
from checks import *
from graphics import Sheet,grid,faint,ink,gray,soft,blue,rust,teal,purple

def draw():
    full=load(OUT/'混跑逐例总表.csv')
    example=indexed(full,'stage','case')['44C','e75HDn-fixed28']
    failed=[r for r in full if r['slow_cores']]
    hidden=sum(int(r['hidden_by_mean']) for r in failed)
    pooled=sum(int(r['hidden_by_pool']) for r in failed)
    require(len(failed)==200 and hidden==186 and pooled==200)
    total=sum(int(example['U'+str(i)]) for i in range(4))
    majority=sum(int(example['U'+str(i)]) for i in (1,3))/total
    q=Sheet(1600,1030,'逐核验收    /    4.4C    ·    e75HDn    ·    固定 28 周期    ·    40 ms',
        '四核平均保留了 93.69% 的进度，CPU 0 只保留了 86.88%',
        '四颗核均与关闭 DMA 时各自的进度比较。CPU 0、2 读依赖链，CPU 1、3 在计算与流式读写之间切换。')
    require(f"{float(example['mean_R']):.2%}"=='93.69%' and f"{float(example['R0']):.2%}"=='86.88%')
    for pos,lab in [(55,'计量对象'),(355,'关闭 DMA 时'),(547,'设备混跑时'),(1358,'进度保留率'),(1544,'低段 / 400')]:
        q.text(pos,207,lab,22,ink,'end' if pos>60 else 'start',700)
    q.text(742,207,'90% 逐核门槛',20,ink,'start',700)
    q.text(547,243,'提交指令数  /  条',18,soft,'end')
    axis=lambda p:604+((p-85)/15)*602
    q.box(48,504,1504,132,faint)
    for p in (85,87.5,90,92.5,95,97.5,100):
        x=axis(p)
        q.line(x,263,x,636,gray if p==90 else grid,2.1 if p==90 else 1,'' if p==90 else '5 5')
        q.text(x,245,f'{p:g}%',18,ink if p==90 else soft,'middle',700 if p==90 else 400)
    for i in range(7):
        y=263+60*i
        if i>=5:y+=6*(i-4)
        q.line(55,y,1544,y,gray if i==4 else grid,1.5)
    for i in range(6):
        y=294+i*60+max(0,i-3)*5
        name='CPU '+str(i) if i<4 else ['四核等权平均','全部提交合并'][i-4]
        value=float(example['R'+str(i)] if i<4 else example[['mean_R','pooled_R'][i-4]])*100
        col=rust if value<90 else blue if i<4 else purple
        q.text(55,y+8,name,22,col,'start',700)
        for x,k in [(355,'U'),(547,'I')]:
            if i<4:a=f"{int(example[k+str(i)]):,}"
            elif i==5:a=f"{sum(int(example[k+str(j)]) for j in range(4)):,}"
            else:a='—'
            q.text(x,y+8,a,22,ink,'end')
        q.dot(axis(value),y,8,col,i>=4)
        q.text(1358,y+8,f'{value:.3f}%',22,col,'end',700)
        q.text(1544,y+8,example['low'+str(i)] if i<4 else '—',22,ink,'end')
    q.text(55,687,f'CPU 1 和 3 在关闭 DMA 时贡献了 {majority:.2%} 的提交指令。合并提交量时，这两颗核占的权重更大。',23,soft)
    q.line(55,718,1544,718,ink,1.7)
    q.text(55,765,f'跨批复核    ·    {len(full)} 条已去重的混跑中，有 {len(failed)} 条至少一颗 CPU 未过全窗门槛',26,ink,weight=700)
    for y,num,lab in [(822,hidden,'先算每核保留率，再等权平均'),(891,pooled,'先合并四核提交，再计算保留率')]:
        q.text(55,y+8,lab,22,ink)
        q.box(454,y-13,748,26,faint)
        q.box(454,y-13,748*num/len(failed),26,purple)
        q.text(1544,y+8,f'会漏掉  {num} / {len(failed)}  条',23,purple,'end',700)
    q.foot('低段按各核单独统计。两颗核在同一个 100 μs 段低于门槛，全系统仍只记一个低段。合计口径未用于验收。',
           '跨批数字按真实进程目录去重，包括成本对照和回放。各类输入数量不同，统计只描述本次样本，不能当作未来漏检概率。')
    q.save('验收-四核平均与逐核进度')

if __name__=='__main__':draw()
