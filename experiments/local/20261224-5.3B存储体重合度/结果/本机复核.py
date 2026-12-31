"""本机从台式机回传的已验证精简表复算。全窗口、事后选择只用于比较，不作在线性能结论。"""
import csv, hashlib
from pathlib import Path
from itertools import combinations

root=Path(__file__).resolve().parent
def read(name):
    with (root/name).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))

h={r['file']:r['sha256'] for r in read('远端文件指纹.csv')}
for f in ['compact.csv','floors.csv','directions.csv','coverage.csv','boundary_brief.csv','quality.csv']:
    assert hashlib.sha256((root/f).read_bytes()).hexdigest()==h[f],f
plan={(int(r['Bank0页数']),int(r['Bank1页数']),'cpu-only' if r['配置']=='U' else r['配置']) for r in read('../本机计划对照表.csv')}
raw=read('compact.csv')
data={(int(r['b0']),int(r['b1']),r['mode']):r for r in raw}
assert set(data)==plan and len(data)==len(raw)==48
U={r['case']:r for r in raw if r['mode']=='cpu-only'}
mix=[r for r in raw if r['mode']!='cpu-only']
assert len(U)==9 and len(mix)==39
for r in mix:
    u=U[r['base_case']]
    assert r['addr']==u['addr'] and r['base_cpu0_ipc']==u['cpu0_ipc']
    assert abs(float(r['cpu0_ipc'])/float(u['cpu0_ipc'])-float(r['cpu0_ratio']))<1e-10
    m=min(float(r['cpu%d_ratio'%j]) for j in range(4))
    assert abs(m-0.90)>1e-10
    assert not int(r['isp_loss']) and not int(r['display_loss'])
    assert int(r['pass_unlimited'])==int(m>=.90)
    for lim in (20,40,80):
        assert int(r['pass'+str(lim)])==int(m>=.90 and int(r['low_slices'])<=lim)
print('6 hashes, 48 matched IDs, 9 U, 39 mixed; summary pass20/40/80/unlimited',
      [sum(int(r[k]) for r in mix) for k in ('pass20','pass40','pass80','pass_unlimited')])
def tiles(r): return int(r['npu0_tiles'])+int(r['npu1_tiles'])
def grants(r):return int(r['npu0_requests'])+int(r['npu1_requests'])
def low(r):return int(r['low_slices'])
for T in (28,36,40,42):
    g=[data[b,b,'fixed'+str(T)] for b in (64,128,256,384,512)]
    print('B1',T,'low',list(map(low,g)),'grants',list(map(grants,g)),'tiles',list(map(tiles,g)))
def sumrow(label,q):
    return [label,len(q),sum(int(r['pass40']) for r in q),sum(map(low,q)),max(map(low,q)),sum(map(tiles,q)),
            sum(abs(int(r['npu0_tiles'])-int(r['npu1_tiles'])) for r in q)]
B=[1024,768,512,256,0]
def choose(b,mode):return data[b,1024-b,mode]
def D(b):return float(choose(b,'fixed40')['D0'])
def target(b):
    return 'one0' if D(b)>.25 else 'one1' if D(b)<-.25 else 'alt'
pairs=[]
for b in B:
    z=[choose(b,k) for k in ('one0','one1','alt')]
    if target(b)!='alt':
        assert min(z[:2],key=low)['mode']==max(z[:2],key=lambda r:float(r['cpu0_ratio']))['mode']==target(b)
    pairs.extend([abs(grants(x)-grants(y))/min(grants(x),grants(y)) for x,y in combinations(z,2)])
print('B2 same-strength pairs',len(pairs),'max grant difference %',max(pairs)*100)
out=[]
for mode in ('fixed40','one0','one1','alt'):
    out.append(sumrow(mode,[choose(b,mode) for b in B]))
out.append(sumrow('按固定40的整窗方向选择单限或轮换',[choose(b,target(b)) for b in B]))
for direction in ('alt','D'):
    out.append(sumrow('仅两端门控，其余全开，'+direction,[
        choose(b,('alt' if direction=='alt' else target(b)) if abs(D(b))>.75 else 'fixed40') for b in B]))
for mode in ('fixed40','alt'):
    out.append(sumrow('中间三组 '+mode,[choose(b,mode) for b in B[1:4]]))
with (root/'B2事后对照.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f)
    w.writerow(['对照（逐布局已实跑结果拼表，不是新策略实测）','组数','通过组数','低段合计','单组最多低段','双NPU总块','逐组两台完成块差的绝对值之和'])
    w.writerows(out)
for r in out:print(*r)
print('middle three loss %',(1-out[-1][5]/out[-2][5])*100)
print('extreme only vs all alt %',(out[5][5]/out[3][5]-1)*100)
