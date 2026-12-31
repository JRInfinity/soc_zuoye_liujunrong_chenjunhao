"""Preregistered supplementary comparison 21. Results on e are exploratory; inspect f separately."""
from checks import *
from fractions import Fraction
from statistics import mean
from directed import FIXED,SEEDS,RATES

def relative(i_s,i_h,u_s,u_h):
    require(min(u_s,u_h)>0 and min(i_s,i_h)>=0)
    s,h=Fraction(i_s,u_s),Fraction(i_h,u_h)
    shortfall=(u_h-i_h)-(u_s-i_s)
    require(shortfall==(u_h-u_s)-(i_h-i_s))
    return dict(U_S=u_s,U_H=u_h,I_S=i_s,I_H=i_h,R_S=float(s),R_H=float(h),
        delta_pp=float(100*(h-s)),more_lost=shortfall,falls=int(h<s))

def analyze(runs):
    db=indexed(runs,'condition','mode')
    text=indexed(load('44C/summary.csv'),'input','mode')
    attr=indexed(load('44C/layout_fingerprints.csv'),'input')
    order=indexed(load(OUT/'44C/程序与物理布局逐输入核对.csv'),'input')
    flow=indexed(load('44C/conservation.csv'),'case')
    proof=indexed(load(OUT/'44C/开关时刻和同拍机会.csv'),'case')
    records=[];cores=[];comparison=[]
    for m,seed,hz,owner in it.product(FIXED,SEEDS,RATES,'ns'):
        left,right=[f'{seed}{hz}{group_id}D{owner}' for group_id in 'SH']
        for key in ('cpu0_sha256','cpu2_sha256','cpu_va','cached','mapped_pages',
                    'resident_sha256','first0','first1'):
            require(attr[left][key]==attr[right][key],key,left,right)
        require(attr[left]['cpu0_pages_sha256']!=attr[right]['cpu0_pages_sha256'])
        require(order[left]['order']==order[right]['order'])
        l,r=db[left,m],db[right,m]
        require(l['period']==r['period']==int(m[5:]) and l['slots']==r['slots'])
        require(l['blocked']==r['blocked']==0 and l['device_us']==r['device_us']==0)
        a,b=(proof[k['case']] for k in (l,r))
        for field in ('period','edges','initial_ps','sha256','ties','transitions'):
            require(a[field]==b[field],left,right,field)
        require(int(a['transitions'])==0)
        meta=dict(mode=m,seed=seed,hz=hz,owner=owner,S=left,H=right,case_S=l['case'],case_H=r['case'])
        bycpu={}
        for i in range(4):
            k=f'cpu{i}_inst'
            v=relative(*[int(text[c,p][k]) for p in (m,'cpu-only') for c in (left,right)])
            eq(v['R_S'],l[f'r{i}'])
            eq(v['R_H'],r[f'r{i}'])
            cores.append(dict(**meta,cpu=i,**v))
            bycpu[f'delta_cpu{i}_pp']=v['delta_pp']
            bycpu[f'additional_loss{i}']=v['more_lost']
        x,y=(flow[z['case']] for z in (l,r))
        volume={}
        for tag in ('npu0','npu1','isp','display'):
            k=tag+'_requests'
            v,w=int(x[k]),int(y[k])
            volume[tag+'_S']=v
            volume[tag+'_H']=w
            volume[tag+'_delta']=w-v
        diff=r['npu_grants']-l['npu_grants']
        require(diff==volume['npu0_delta']+volume['npu1_delta'])
        require(diff+volume['isp_delta']+volume['display_delta']==l['idle']-r['idle'])
        details={}
        for k in ('slots','grants','idle','npu_grants','tiles0','tiles1','tiles','gap0','gap1','gap',
                  'isp_loss','display_loss','rmin','worst_core','low','longest','primary','target'):
            details[k+'_S']=l[k]
            details[k+'_H']=r[k]
        records.append(dict(**meta,**bycpu,**volume,**details,delta_grants=diff,
            delta_grants_pct=diff*100/l['npu_grants'],near=int(100*abs(diff)<=l['npu_grants']),
            exact_npu_total=int(diff==0),exact_by_device=int(all(volume[k+'_delta']==0 for k in ('npu0','npu1','isp','display'))),
            delta_low=r['low']-l['low'],delta_longest=r['longest']-l['longest'],delta_tiles=r['tiles']-l['tiles'],
            exact_each_tiles=int(l['tiles0']==r['tiles0'] and l['tiles1']==r['tiles1'])))
    for (mode,seed),z in group(records,'mode','seed').items():
        require(len(z)==4)
        col=lambda k:[row[k] for row in z]
        differences=col('delta_cpu0_pp')
        comparison.append(dict(mode=mode,seed=seed,pairs=len(z),
            cpu0_declines=sum(v<0 for v in differences),min_cpu0_pp=min(differences),max_cpu0_pp=max(differences),
            mean_cpu0_pp=mean(differences),mean_cpu2_pp=mean(col('delta_cpu2_pp')),
            gap_adverse=sum(r['gap_H']>r['gap_S'] for r in z),low_more=sum(d>0 for d in col('delta_low')),
            min_delta_low=min(col('delta_low')),max_delta_low=max(col('delta_low')),
            near=sum(col('near')),identical_NPU=sum(col('exact_npu_total')),identical_4src=sum(col('exact_by_device')),
            max_abs_pct=max(map(abs,col('delta_grants_pct'))),same_each_tiles=sum(col('exact_each_tiles')),
            S_main=sum(col('primary_S')),H_main=sum(col('primary_H')),S_short=sum(col('target_S')),H_short=sum(col('target_H'))))
    require(len(records)==40 and len(cores)==160 and len(comparison)==10)
    emit('44C/同档集中与均匀逐条件.csv',records)
    emit('44C/同档集中与均匀每核提交.csv',cores)
    emit('44C/同档集中与均匀分种子复查.csv',comparison)
    print('Layout concentration pairs checked:',len(records),'fixed-rate pairs and',len(cores),'per-CPU differences')
    return records,cores,comparison

def test():
    z=relative(812655,777039,896160,894384)
    require(z['falls'] and z['more_lost']==33840 and round(z['delta_pp'],3)==-3.802)
    require(relative(8,16,10,20)['delta_pp']==0.0)
    require(relative(8,8,10,9)['falls']==0)

def figure():
    from graphics import Sheet,teal,ink,blue,gray,grid,soft,ochre,faint,purple,rust
    pairs=indexed([r for r in load(OUT/'44C/同档集中与均匀逐条件.csv') if r['mode']=='fixed28'],'S')
    cpu=indexed([r for r in load(OUT/'44C/同档集中与均匀每核提交.csv')
                 if r['mode']=='fixed28' and r['cpu']=='0'],'S')
    q=Sheet(1600,1000,'4.4C    /    固定 28 周期，保持 NPU 物理页不变    ·    8 对输入    ·    每次 40 ms',
       '相同的 NPU 总授权量下，CPU 0 页面集中使保留率降低 3.22 至 3.80 个百分点',
       '在每一对中，四核运行同样的程序，两台 NPU 使用相同的物理页。CPU 0 的进度分别对照该布局下关掉四路 DMA 的四核运行。')
    q.dot(64,196,7,blue)
    q.text(85,204,'均匀布局  S',22,blue,weight=700)
    q.dot(305,196,7,ochre,True)
    q.text(326,204,'集中布局  H',22,ochre,weight=700)
    q.text(1540,204,'差值取集中减均匀    ·    n 与 s 是两台 NPU 互换地址前后',21,soft,'end')
    for pos,title in [(55,'种子'),(151,'视频'),(272,'归属')]:
        q.text(pos,261,title,21,ink,weight=700)
    q.text(625,261,'CPU 0 进度保留率',23,ink,'middle',700)
    for end,title,unit in [(1014,'CPU 0 差','百分点'),(1190,'低段增量','每窗共 400 段'),(1379,'授权差','两台 NPU 合计'),(1543,'完成差','合计块数')]:
        q.text(end,261,title,21,ink,'end',700)
        q.text(end,300,unit,17,soft,'end')
    lower=math.floor(min(float(x[k])*100 for x in cpu.values() for k in ('R_S','R_H')))
    upper=math.ceil(max(float(x[k])*100 for x in cpu.values() for k in ('R_S','R_H')))
    lower=min(86,lower);upper=max(92,upper)
    xv=lambda v:415+(v-lower)/(upper-lower)*430
    for j in range(lower,upper+1):
        x=xv(j)
        q.line(x,322,x,864,gray if j==90 else grid,2 if j==90 else 1,'5 5' if j!=90 else '')
        q.text(x,301,str(j)+'%',18,ink if j==90 else soft,'middle',700 if j==90 else 400)
    for i,(seed,hz,j) in enumerate(it.product('ef',(75,90),'ns')):
        k=f'{seed}{hz}SD{j}';p=pairs[k];v=cpu[k]
        y=356+i*68
        q.line(55,y-34,1545,y-34,gray if i==4 else grid,2 if i==4 else 1)
        if i in (0,4):q.text(55,y+7,seed+'  '+('发现' if not i else '复查'),19,teal,weight=700)
        q.text(151,y+7,str(hz)+' Hz',20,ink)
        q.text(292,y+7,j,21,ink,'middle')
        s,h=100*float(v['R_S']),100*float(v['R_H'])
        q.line(xv(h),y,xv(s),y,gray,2.2)
        for z,col,isopen in [(s,blue,False),(h,ochre,True)]:
            q.dot(xv(z),y,7,col,isopen)
            right=(z==max(s,h))
            q.text(xv(z)+(14 if right else -14),y+7,format(z,'.2f'),19,col,'start' if right else 'end',700)
        q.text(1014,y+7,format(float(v['delta_pp']),'+.2f'),21,ink,'end',700)
        for x,key in [(1190,'delta_low'),(1379,'delta_grants'),(1543,'delta_tiles')]:
            val=int(p[key])
            q.text(x,y+7,format(val,'+,d') if val else '0',21,ink,'end')
    q.line(55,866,1545,866)
    q.foot('90% 为全窗逐核门槛。低段指任一核保留率低于 90% 的 100 μs 段。NPU 获准请求不含视频。合计完成数相同也可能有不同的请求时序。',
           '种子 e 的结果启发了这项补充配对，随后用 f 复查。结论限于两种物理页布局的总体差异。其他四种固定间隔及逐核原始提交数另列。')
    q.save('44C-同档访问集中对照')
