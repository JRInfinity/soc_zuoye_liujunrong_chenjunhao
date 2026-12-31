"""Compress actual probe and per-device gating times for the 40 ms evidence viewer."""
from checks import *
import c4,directed,width
from graphics import label
N=400
D=100
FRAMES='0123456789abcdefghijk' # multiples of 5 us
TITLES={'demand':'按需探测','hybrid':'混合采样','alert':'仅等待读数改档','rd':'按需回放','rh':'混合回放',
        'bank':'按存储体重叠','active':'单台探测选择','neutral':'探测后轮换','probe':'只做单台探测',
        'one0':'只限 NPU 0','one1':'只限 NPU 1','alt':'交替限制','both':'同时限制'}
TITLES.update({q+str(t):('周期探测 ' if q=='p' else '只探测 ')+f'{t:,} μs' for q,t in it.product('pq',(500,1000,2000))})

def coverage(masked):
    amount=[[0]*N for _ in range(2)]
    last=total=0
    for start,end,bits in masked:
        require(last<=start<end<=N*D and bits in (1,2,3),start,end,bits)
        last=end
        total+=(end-start)*bits.bit_count()
        for j in range(start//D,(end-1)//D+1):
            delta=min(end,(j+1)*D)-max(start,j*D)
            require(0<delta<=D)
            for i in (0,1):
                if bits & (1<<i):amount[i][j]+=delta
    require(total==sum(map(sum,amount)))
    def encode(row):
        require(all(0<=x<=D and x%5==0 for x in row))
        return ''.join(FRAMES[x//5] for x in row)
    return [encode(z) for z in amount],list(map(sum,amount))

for k,desc in {'u20':'定长 20 μs','u100':'定长 100 μs','h96':'阈值 96','he':'阈值 138','hl':'阈值 346','h1024':'阈值 1,024'}.items():
    TITLES[k]=desc
    TITLES['r'+k]=desc+' 回放'

def c4_data(stage='43C'):
    rows=indexed(load(stage+'/control.csv'),'input','mode')
    evidence={}
    for (condition,mode),r in rows.items():
        if stage=='43D':
            replay=mode in width.REPLAY
            q=dict(rows[condition,mode[1:]],mode='hybrid',w=50) if replay else None
            r=dict(r,mode='rh' if replay else 'hybrid',w=50)
        else:
            replay=mode in c4.REPLAY or mode.startswith('q')
            q=rows.get((condition,c4.REPLAY.get(mode)))
        actions,profile=c4.recover(r,q)
        windows=[]
        changes=[]
        for e in actions:
            t=e['t'];m=t+e['masked_us']
            if m>t:windows.append((t,m,3))
            if e['slow_us']:changes.append([m,e['end']])
        frames,budget=coverage(windows)
        require(budget==[profile['masked_us']]*2)
        require(sum(b-a for a,b in changes)==profile['slow_us'])
        evidence[r['case']]=dict(gate=frames,exposure=budget,slow=changes,slowUs=profile['slow_us'],
                n0=profile['n0'],n1=profile['n1'],starts=profile['starts'],blocked=profile['blocked'],
                widths=[profile[f'w{w}'] for w in (20,50,100)],costOnly=replay,sourceData=f'data/{stage}/control.csv')
    return evidence

def directed_data():
    votes={}
    for mode in directed.DYNAMIC:
        rows=load(OUT/f'44C/{mode}逐周期判定.csv')
        for k,events in group(rows,'case').items():votes[k]={int(z['k']):z['choice'] for z in events}
    evidence={}
    for r in load(OUT/'44C/逐例指标.csv'):
        mode=r['mode']
        if mode not in directed.TAGGED:continue
        decisions=votes.get(r['case'],{})
        windows=[(i*1000+t,i*1000+u,m) for i in range(40) for t,u,m in directed.gated(mode,i,decisions.get(i,'a'))]
        frames,budget=coverage(windows)
        require(budget==[int(r['mask0_us']),int(r['mask1_us'])])
        evidence[r['case']]=dict(gate=frames,exposure=budget,slow=[],slowUs=0,
          n0=int(r['n0']),n1=int(r['n1']),blocked=int(r['blocked']),costOnly=mode in directed.COST_ONLY,
          votes=''.join(decisions.get(j,'-') for j in range(40)) if decisions else '',
          sourceData=f'data/44C/{mode}_votes.csv' if mode in directed.DYNAMIC else 'data/44C/dose.csv')
    return evidence

def additional(tables):
    result={}
    for stage,title,detail,doc,order in (
        ('43C','双台探测','暂停两台 NPU 的新发出，观察 CPU 提交是否加快。暂停、过渡和改档都计入 40 ms。只探测及回放仅用于拆分成本。',
         '4.3C-闭环探测与成本.md',c4.FIXED+c4.ADAPT+('p500','p1000','p2000','demand','hybrid','alert','q500','q1000','q2000','rd','rh')),
        ('43D','采样时长','在四个此前已分析的输入上检查提前结束与超时。固定间隔和阈值 320 引用双台探测原件。回放仅用于拆分成本，各阈值的表现属于功能补测。',
         '4.3D-提前结束和超时.md',c4.FIXED+('hybrid','u20','u100','h96','he','hl','h1024')+width.REPLAY),
        ('44C','定向限速','单台或同时限制新授权。原地址、CPU 0 均匀与集中访问分开比较。每次只限一台时另一台不能补用。只探测和探测后轮换仅用于对照。',
         '4.4C-定向限速实测.md',directed.FIXED+directed.TAGGED)):
        if not (IN/stage/'summary.csv').exists() or not (OUT/stage/'逐例指标.csv').exists():continue
        tracks=load('43C/feedback_tracks.csv') if stage=='43C' else []
        tables[stage]=[load(stage+'/summary.csv'),load(stage+'/low_masks.csv'),tracks]
        records=c4_data(stage) if stage.startswith('43') else directed_data()
        for k,v in records.items():require(k not in result);result[k]=v
        result[stage]=dict(title=title,detail=detail,doc=doc,order=order)
    return result

def describe(stage,condition):
    if stage in ('43C','43D'):
        if condition=='D5':return '开发 · 5,000 μs 同步 · 75 Hz'
        if condition=='D1':return '开发 · 100 μs 同步 · 75 Hz'
        name='同步错位' if condition[1]=='S' else '异步'
        return f'种子 {condition[0].upper()} · {name} · {condition[2:]} Hz'
    s,h,a=directed.INPUTS[condition]
    q='原地址' if a=='O' else ('均匀' if a[0]=='S' else '偏置')+(' · 0 用 P' if a[-1]=='n' else ' · 1 用 P')
    return f'种子 {s.upper()} · {h} Hz · '+q

def append_tabs(add,row,extra):
    for stage in ('43C','43D','44C'):
        if stage not in extra:continue
        config=extra[stage]
        file=stage+'/逐例指标.csv'
        items=group(load(OUT/file),'condition')
        choices=[]
        identity=c4.HELD+c4.DEV if stage=='43C' else tuple(directed.INPUTS)
        if stage=='43D':
            identity=width.INPUT
            fixed=[r for r in load(OUT/'43C/逐例指标.csv') if r['condition'] in identity and r['mode'] in c4.FIXED+('hybrid',)]
            joined=[dict(source='43C',**r) for r in fixed]+[dict(source='43D',**r) for r in load(OUT/file)]
            file='43D/含原始阈值和固定间隔.csv'
            emit(file,joined)
            items=group(joined,'condition')
        for cond in identity:
            sample=indexed(items[cond],'mode')
            require(set(config['order'])==set(sample))
            rows=[]
            for mode in config['order']:
                item=row(sample[mode])
                item['title']=TITLES.get(mode,label(mode))
                if stage=='43D' and mode=='hybrid':item['title']='原阈值 320'
                item['control']=extra.get(item['k'],{}).get('costOnly',False)
                rows.append(item)
            choices.append((describe(stage,cond),rows))
        add(stage,config['title'],config['detail'],config['doc'],'复算/'+file,choices)

def test():
    a,b=coverage([(100,210,3),(250,280,1)])
    require(a[0][:3]=='0k8' and a[1][:3]=='0k2' and b==[140,110])
    for mode in directed.TAGGED:
        windows=[(1000*k+x,1000*k+y,m) for k in range(40) for x,y,m in directed.gated(mode,k)]
        grid,budget=coverage(windows)
        require(sum(budget)==(4800 if mode=='probe' else 20000))
        require(len(grid[0])==len(grid[1])==400)
    print('Verified segment clipping and per-device timeline encoding.')
