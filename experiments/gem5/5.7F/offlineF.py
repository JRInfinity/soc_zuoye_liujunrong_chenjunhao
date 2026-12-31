"""Portable audit of integer records. No simulator, environment, third-party packages or local root assumptions."""
import csv,hashlib,gzip,sys,json,io,re,os,argparse
from pathlib import Path
from collections import Counter,defaultdict
from itertools import groupby
from fractions import Fraction as Q
if not __debug__:raise RuntimeError('requires assertions')
ROOT=Path(__file__).resolve().parent
def read(p):
    p=Path(p)
    with (gzip.open if p.suffix=='.gz' else open)(p,'rt',encoding='utf-8-sig',newline='') as f:yield from csv.DictReader(f)
def keyed(path):
    a=list(read(path));b={q['case']:q for q in a};assert len(b)==len(a)
    return b
def sha(p):
    h=hashlib.sha256()
    with open(p,'rb') as f:
        for x in iter(lambda:f.read(1<<20),b''):h.update(x)
    return h.hexdigest()
def hashed(sig):
    n=0
    for line in Path(sig).read_text(encoding='utf8').splitlines():
        h,p=line.split(None,1)
        assert sha(p)==h,p
        n+=1
    return n
def sumint(w,k):return sum(int(s[k]) for s in w)
def scores(S,M,files):
    cal=[(int(r['targets']),int(r['wait'])) for r in read('upstream/calibration.csv')]
    assert len(cal)==4
    us={};pre={};done=set();tw=tc=0
    for filename in files:
        for name,rs in groupby(read(filename),lambda z:z['case']):
            w=list(rs)
            assert name not in done and len(w)==400,name
            done.add(name);tw+=400
            m=S[name];u=m['base_case'];mode=m['role'];no=(mode=='U')
            if no:
                assert u==name
                us[u]=[[int(x['cpu%d_inst'%i]) for i in range(4)] for x in w]
            assert u in us and S[u]['input']==m['input']
            if not no:
                fields=['slots','grants','isp','display','npu0','npu1','tiles0','tiles1','mask']+['bank%d'%i for i in range(6)]+['cpu%d_%s'%(i,k) for i in range(4) for k in ['inst','cycles','targets','target_ticks']]
                p=tuple(x[k] for x in w[:5] for k in fields)
                assert pre.setdefault(u,p)==p,(name,'pre-gate')
            masks=[];widths=[];prev=0
            rolling=[[0]*16 for _ in range(6)];hist=[]
            for j,x in enumerate(w):
                assert int(x['slice'])==j+1 and x['base_case']==u and int(x['begin_tick'])==30_000_000_000+j*100_000_000 and int(x['end_tick'])==30_000_000_000+(j+1)*100_000_000
                flag=0;valid=[];cpu=[]
                for i,(ct,cw) in enumerate(cal):
                    k='cpu%d_'%i;ii,cc,bi,bc,h,l=[int(x[a]) for a in (k+'inst',k+'cycles','base_'+k+'inst','base_'+k+'cycles',k+'targets',k+'target_ticks')]
                    assert bi==us[u][j][i] and bi>0 and cc==bc==100000 and h==int(x['targets%d'%i])
                    if 10*ii*bc<9*bi*cc:flag|=1<<i
                    cpu.append((ii,h))
                    q=Q(l*ct,h*cw) if h>=32 else None
                    assert x['S%d'%i]==(str(q) if q!=None else 'NA'),(name,j,i,'S')
                    if q!=None:valid.append(q)
                assert x['S']==(str(max(valid)) if valid else 'NA')
                masks.append(flag);assert x['mask']==format(flag,'x'),(name,j,'flag')
                v=[list(map(int,x['bank%d'%i].split('|'))) for i in range(6)]
                hist.append(v);item=hist.pop(0) if len(hist)>5 else None
                for i,z in enumerate(v):
                    assert len(z)==16 and min(z)>=0
                    if i<4:assert sum(z)==int(x['reads%d'%i])
                    for a in range(16):rolling[i][a]+=z[a]-(item[i][a] if item else 0)
                sizes=list(map(sum,rolling));match=qmask=busy=0;rs=[]
                if j>=4 and min(sizes[4:])>=32:
                    for i in range(4):
                        if sizes[i]<32:continue
                        pair=[Q(sum(a*b for a,b in zip(rolling[i],rolling[l])),sizes[i]*sizes[l]) for l in (4,5)]
                        assert x['R%d0'%i]==str(pair[0]) and x['R%d1'%i]==str(pair[1])
                        rs+=pair
                        if max(pair)*20<=17:continue
                        bit=1<<i;match|=bit
                        ii,h=cpu[i];r=sum(v[i])
                        if ii>0:
                            if r==h==0 or (mode not in ['Multi12','Zero12','Zero20','P16','P20'] and 32<=r<800 and 32<=h<1024 and 125*r<=3*ii):qmask|=bit
                            if r>=1024 or (r>=256 and h>=1536):busy|=bit
                assert x['P']==(str(max(rs)) if rs else 'NA'),(name,j,'P')
                width=int(x['width']);widths.append(width)
                assert width==prev,(name,j,width,prev)
                if 4<=j<399:
                    nxt=w[j+1];tc+=1
                    if mode in ('Zero20','Multi12','P12'):
                        assert (match,qmask,busy)==tuple(int(nxt[f]) for f in ('matched','quiet','dense')),(name,j,'branch')
                    if mode in ('F40','U'):prev=0
                    elif rs:
                        if not match:prev=0
                        elif mode in ('P40','P12','P16','P20'):prev={'P40':4,'P12':12,'P16':16,'P20':20}[mode]
                        elif busy:prev=20 if mode in ('Zero20','Multi12') else 12
                        elif mode in ('Joint','Zero12','Zero20','Multi12') and qmask==match:prev=0
                        elif mode=='Multi12' and sum(1 for i,(ii,h) in enumerate(cpu) if match&(1<<i) and ii and (h or sum(v[i])))>=2:prev=12
                        else:prev=4
                assert int(x['slots'])==(0 if no else 2500)
                assert sum(int(x[k]) for k in ['npu0','npu1','isp','display'])==int(x['grants'])
                assert int(x['grants'])+int(x['natural_idle'])+int(x['blocked'])==int(x['slots'])
                for i,source in enumerate(('npu0','npu1','isp','display')):
                    def val(k):return int(x[f'device{i}_'+k])
                    assert val('new')==int(x[source]) and val('new')-val('accept')==val('retained_delta') and val('accept')-val('response')==val('inflight_delta'),(name,j,source)
            assert M[name]['low_mask']==''.join(format(f,'x') for f in masks)
            assert sum(bool(z) for z in masks)==int(m['low_slices']) and sum(z.bit_count() for z in masks)==int(m['low_core_slices'])
            assert max((len(list(l)) for b,l in groupby(masks,key=bool) if b),default=0)==int(m['longest_low_slices'])
            hits=[]
            for i in range(4):
                k='cpu%d_'%i;ii,cc,bi,bc=[sumint(w,a) for a in (k+'inst',k+'cycles','base_'+k+'inst','base_'+k+'cycles')]
                assert [ii,cc,bi,bc]==[int(m[a]) for a in (k+'inst',k+'cycles','base_'+k+'inst','base_'+k+'cycles')]
                assert sum(bool(n&(1<<i)) for n in masks)==int(m['low%d'%i])
                assert abs(ii*bc/(cc*bi)-float(m[k+'ratio']))<1e-13
                hits.append(10*ii*bc>=9*bi*cc)
            assert sumint(w,'work_stores' if m['unit']=='updates_8B' else 'work_loads')==int(m['useful'])
            assert sumint(w,'work_cpu2_stores' if m['unit2']=='updates_8B' else 'work_cpu2_loads')==int(m['useful2'])
            for i in [0,1]:
                tile=sumint(w,'tiles%d'%i)
                assert int(m['npu%d_tiles'%i])==tile
                if not no:
                    assert sumint(w,'npu%d'%i)-20*tile==int(m['npu%d_unfinished_delta'%i])
            for k in ('isp_loss','display_loss','slots','grants','natural_idle','isp_requests','display_requests','npu0_requests','npu1_requests','blocked0','blocked1','gate_idle'):
                assert sumint(w,k.replace('_requests',''))==int(m[k]),(name,k)
            if not no:
                media=int(m['isp_loss'])==int(m['display_loss'])==0
                assert int(m['isp_due'])==int(m['display_due'])==int(m['hz'])*1080*40//1000
                for l in [20,40,80,400]:
                    assert int(m['pass'+(str(l) if l<400 else '_unlimited')])==int(all(hits) and media and int(m['low_slices'])<=l)
            for z in (0,4,8,12,16,20):assert widths.count(z)==int(m['width%d'%z])
            for i in range(2):assert int(m[f'mask{i}_us'])==sum(widths[j]*(2+(j%2==i)) for j in range(400))
    assert done==set(S)
    print('PASS integer progress, U, every P/S and width, 4-source traffic, thresholds',len(done),tw,tc,flush=True)
