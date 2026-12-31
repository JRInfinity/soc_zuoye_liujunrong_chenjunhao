"""按已传回的精简表复算，完整事件与原始统计的核验在台式机进行。"""
from pathlib import Path
from hashlib import sha256
from math import isclose
import csv
root=Path(__file__).resolve().parent
def read(f):
    with (root/f).open(encoding='utf-8-sig',newline='') as stream:
        return list(csv.DictReader(stream))
def n(r,k):return int(r[k])
def tiles(r):return n(r,'npu0_tiles')+n(r,'npu1_tiles')
def grants(r):return n(r,'npu0_requests')+n(r,'npu1_requests')
for r in read('远端文件指纹.csv'):
    assert sha256((root/r['file']).read_bytes()).hexdigest()==r['sha256']
    assert len(read(r['file']))==n(r,'rows')
raw=read('roles.csv')
R={r['case']:r for r in raw}
M={(n(r,'b0'),r['mode']):r for r in raw}
B=[1024,768,512,256,0]
def name(k):return 'cpu-only' if k=='U' else 'fixed'+k[1:] if k[0]=='F' else k.lower()
plan={(n(x,'核0在Bank0页数'),name(x['角色'])) for x in read('../5.4C本机核对清单.csv')}
assert len(R)==len(M)==60 and set(M)==plan
for (b,m),r in M.items():
    assert n(r,'b1')==1024-b and r['base_case']==M[b,'cpu-only']['case']
    if m=='cpu-only':continue
    assert not n(r,'isp_loss') and not n(r,'display_loss')
    assert min(float(r[f'cpu{i}_ratio']) for i in range(4))>.9
    for cap in (20,40,80):assert n(r,'pass'+str(cap))==(n(r,'low_slices')<=cap)
    if m.startswith(('ps','s')):assert n(r,'highs')==n(r,'rejected')+n(r,'pulses')
    if m.startswith('p'):assert n(r,'gate_windows')==(395 if b in (1024,0) else 0) and n(r,'changes')==int(b in (1024,0))
old={r['case']:r for r in read('../../20261224-5.4A在线门控/结果/primary.csv')}
for x in read('regressions.csv'):
    r=R[x['case']];q=old[x['ref']]
    assert n(x,'differences')==0 and n(x,'native_segments')==400
    for k in ['low_slices','npu0_tiles','npu1_tiles','npu0_requests','npu1_requests','gate_windows','changes']:
        assert n(r,k)==n(q,k)
    for i in range(4):assert isclose(float(r[f'cpu{i}_ratio']),float(q[f'cpu{i}_ratio']),abs_tol=1e-12)
print('7 SHA-256 checks, 60 plan items, 20 historical regressions: PASS')
for x in read('coverage.csv'):
    rows=[M[b,x['mode']] for b in B]
    assert sum(map(tiles,rows))==n(x,'tiles') and sum(map(grants,rows))==n(x,'npu_requests')
    assert [n(r,'low_slices') for r in rows]==list(map(int,x['lows'].split('|')))
    for k in ['pass20','pass40','pass80','pulses','highs','gate_windows','changes','rejected']:
        assert sum(n(r,k) for r in rows)==n(x,k)
    print(x['mode'],x['pass40'],x['tiles'],sum(n(r,'low_slices') for r in rows),x['max_low'],x['pulses'])
for x in read('common.csv'):
    z=[(M[b,x['lhs']],M[b,x['rhs']]) for b in B]
    z=[(a,b) for a,b in z if n(a,'pass40') and n(b,'pass40')]
    assert len(z)==n(x,'common')
    l,r=[sum(tiles(p[i]) for p in z) for i in (0,1)]
    assert (l,r,l-r)==tuple(n(x,k) for k in ['tiles_l','tiles_r','tiles_diff'])
    assert isclose(l/r-1,float(x['rel_tiles']),abs_tol=1e-12)
    assert sum(n(a,'low_slices')-n(b,'low_slices') for a,b in z)==n(x,'low_diff')
for x in read('matched_pm.csv'):
    a=R[x['ps']];b=R[x['pm']]
    assert n(a,'pulses')==n(b,'pulses')==n(x,'n')==39
    assert n(a,'gate_windows')==n(b,'gate_windows') and n(x,'gate_diff')==0
    assert grants(a)-grants(b)==n(x,'auth_diff')
print('23 joint-pass contrasts and 10 same-count contrasts: PASS')
for base in ['40','39']:
    for l,r in [('ps','p'),('ps','pm')]:
        z=[(M[b,l+base],M[b,r+base]) for b in B]
        print(l+base,r+base,[(n(a,'low_slices')-n(b,'low_slices'),tiles(a)-tiles(b)) for a,b in z])
