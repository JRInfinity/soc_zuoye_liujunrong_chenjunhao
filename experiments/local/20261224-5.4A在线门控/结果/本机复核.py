"""从台式机回传的紧凑表重算。原始逐窗和事件记录由台式机独立校验。"""
from pathlib import Path
import csv
import hashlib
from math import isclose
base=Path(__file__).resolve().parent
def read(path):
    with (base/path).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))
def num(r,k): return int(r[k])
def key(r):return int(r['b0']),int(r['b1']),r['mode']
for r in read('远端文件指纹.csv'):
    assert hashlib.sha256((base/r['file']).read_bytes()).hexdigest()==r['sha256']
    assert len(read(r['file']))==int(r['rows'])
primary=read('primary.csv')
allrows=primary+read('sensitivity.csv')
matrix={key(r):r for r in allrows}
assert len(matrix)==len(allrows)==45
labels={'A+轮换':'arr','P+轮换':'prr','P+D':'pd'}
expected=set()
for r in read('../5.4A本机核对清单.csv'):
    name=labels.get(r['角色'],r['角色'])
    if r['类别']=='阈值对照':name+=r['门控规则'][-2:]
    expected.add((int(r['Bank0页数']),int(r['Bank1页数']),name))
assert expected==set(matrix)
old={key(r):r for r in read('../../20261224-5.3B存储体重合度/结果/compact.csv')}
common=set(matrix)&set(old)
assert len(common)==16
for k in common:
    for col in ('low_slices','npu0_requests','npu1_requests','npu0_tiles','npu1_tiles','isp_loss','display_loss'):
        assert matrix[k][col]==old[k][col],(k,col)
    for i in range(4):
        col='cpu%d_ratio'%i
        assert isclose(float(matrix[k][col]),float(old[k][col]),abs_tol=1e-12)
for (a,b,m),r in matrix.items():
    assert r['base_case']==matrix[a,b,'cpu-only']['case'] and r['origin']=='new'
    if m=='cpu-only': continue
    assert num(r,'tiles')==num(r,'npu0_tiles')+num(r,'npu1_tiles')
    assert num(r,'isp_loss')==num(r,'display_loss')==0
    assert min(float(r['cpu%d_ratio'%i]) for i in range(4))>.90
    for cap in (20,40,80):
        assert int(num(r,'low_slices')<=cap)==num(r,'pass'+str(cap))
    if m in ('arr','prr','pd','prr80','prr90'):
        assert num(r,'decisions')==395 and num(r,'missing')==0
        assert num(r,'gate_windows') in (0,395)
        assert num(r,'changes')==int(num(r,'gate_windows')>0)
    if m in ('prr80','prr90'):
        for col in ('gate_windows','changes','low_slices','tiles','gate_idle','npu0_requests','npu1_requests','npu0_tiles','npu1_tiles'):
            assert r[col]==matrix[a,b,'prr'][col]
assert sum(num(r,'decisions') for r in allrows)==9875
print('PASS 6 file hashes, 45 cases, 16 shared cases, 9875 decisions (counts)')
for row in read('coverage.csv'):
    group=[r for r in allrows if r['mode']==row['mode']]
    assert len(group)==5
    for col in ('pass40','pass20','pass80','tiles','gate_windows','changes','decisions','only0','only1','rr'):
        assert num(row,col)==sum(num(r,col) for r in group)
    print(row['mode'],sum(num(r,'low_slices') for r in group),row['tiles'],row['pass40'])
for row in read('contrast.csv'):
    a,b=row['mode'],row['ref']
    pairs=[(r,matrix[x,y,b]) for (x,y,m),r in matrix.items() if m==a and num(r,'pass40') and num(matrix[x,y,b],'pass40')]
    u,v=[sum(num(z[i],'tiles') for z in pairs) for i in (0,1)]
    assert (len(pairs),u,v,u-v)==tuple(num(row,k) for k in ('common','common_tiles','ref_tiles','delta'))
    assert isclose(u/v-1,float(row['common_ratio_delta']),abs_tol=1e-12)
print('PASS 11 throughput contrasts on jointly passing cases')
for i in [1024,768,512,256,0]:
    group=[matrix[i,1024-i,k] for k in ('alt','arr','prr','pd')]
    print(i,'P-RR minus A-RR tiles',num(group[2],'tiles')-num(group[1],'tiles'),'low', [num(r,'low_slices') for r in group])
