"""Independent decode for the measured single-channel RoRaBaCoCh address space.
The CPU page stress control and the default mapping are different populations.
"""
from checks import *
from sources import signed,sign,TOLS
from probes import floatrow
from fractions import Fraction
BASE=0
SIZE=512*2**20
PAGE=4096
LINE=64
ROW=1024*8
RANKS=2
BANKS=8
COUNT=17
LAYOUTS=tuple(''.join(v) for v in it.product('SH','RCD','ns'))

def dec(pa):
    require(BASE<=pa<BASE+SIZE and pa%LINE==0,pa)
    row,offset=divmod(pa-BASE,ROW)
    row,bank=divmod(row,BANKS)
    row,rank=divmod(row,RANKS)
    return rank,bank,row,offset

def address(rank,bank,row,offset):
    pa=BASE+((row*RANKS+rank)*BANKS+bank)*ROW+offset
    require(dec(pa)==(rank,bank,row,offset))
    return pa

def ring(page_table):
    require(set(page_table)==set(range(COUNT)) and len(set(page_table.values()))==COUNT)
    require(all(a%PAGE==0 and BASE<=a<=BASE+SIZE-PAGE for a in page_table.values()))
    locations={}
    for j in range(3):
        for i in range(4):
            locations[(('weight','input0','input1')[j],i)]=j*256+LINE*i
    for j in range(64):
        for i in range(16):locations[('output'+str(j),i)]=1024*(1+j)+LINE*i
    require(max(locations.values())+64==66560)
    mapped={key:page_table[off//PAGE]+off%PAGE for key,off in locations.items()}
    require(len(set(mapped.values()))==len(locations)==1036)
    for k,off in locations.items():
        require(mapped[k]%PAGE==off%PAGE and mapped[k]%LINE==0)
    return mapped

def parse_num(k):
    try:return int(k)
    except ValueError:return int(k,0)

def verify_pages(pages):
    observed=indexed(pages,'layout','npu','page')
    require(set(group(pages,'layout'))==set(LAYOUTS) and len(observed)==len(LAYOUTS)*2*COUNT)
    def get(layout,i,j):return parse_num(observed[layout,str(i),str(j)]['pa'])
    audit=[]
    for kind in LAYOUTS:
        c,mode,owner=kind
        m=[]
        for i in (0,1):
            tab={j:get(kind,i,j) for j in range(COUNT)}
            for j,pa in tab.items():
                loc=observed[kind,str(i),str(j)]
                require(dec(pa)==tuple(parse_num(loc[f]) for f in ('rank','bank','row','offset')),kind,i,j,loc)
                other=kind[:2]+('s' if owner=='n' else 'n')
                require(get(other,1-i,j)==pa,kind,i,j,'swap mismatch')
            m.append(ring(tab))
        require(not (set(m[0].values())&set(m[1].values())),kind,'alias between NPUs')
        first=int(owner=='s')
        p=[dec(get(kind,first,j)) for j in range(COUNT)]
        q=[dec(get(kind,1-first,j)) for j in range(COUNT)]
        require(all(get(kind,first,j)==get('SRn',0,j) for j in range(COUNT)))
        require(all(get(kind,1-first,j)==get('S'+mode+'n',1,j) for j in range(COUNT)))
        require(len(set(z[0] for z in p+q))==1 and len(set(z[1] for z in p))==len(set(z[1] for z in q))==1)
        require(all(u[-1]==0 and v[-1]==PAGE for u,v in zip(p,q)))
        same=sum(u[:3]==v[:3] for u,v in zip(p,q))
        common={u[:3] for u in p}&{v[:3] for v in q}
        require(same==len(common)==(COUNT if mode=='R' else 0))
        require((p[0][1]==q[0][1])==(mode!='D'))
        if mode=='D':
            for j,v in enumerate(q):
                w=dec(get('SCn',1,j))
                require(v[0]==w[0] and v[1]!=w[1] and v[2:]==w[2:],'multiple decoded fields changed',j)
        audit.append(dict(layout=kind,controller=first,rank=p[0][0],bank_P=p[0][1],bank_Q=q[0][1],
            matched_rows=same,unique_rows=len({z[:3] for z in p+q}),
            unique_lines_0=len(m[0]),unique_lines_1=len(m[1]),overlap=0))
    return audit

def contrast(n,s,tol):
    a,b=sign(n,tol),sign(s,tol)
    if 'na' in (a,b):label='invalid'
    elif 'tie' in (a,b):label='indistinct'
    elif a==b:label='id'+a
    else:label='follows_P' if a=='0' else 'follows_Q'
    return label

def exchange(rows):
    vals=[];cross=[]
    for r in rows:
        d=r['layout']
        t,cpu=int(r['t']),int(r['cpu'])
        raw={k:int(r[k]) for k in ('a','b0','b1','b01','u')}
        effects=signed(raw['a'],raw['b0'],raw['b1'],raw['b01'],raw['u'])
        vals.append(dict(layout=d,condition=d[:2],placement=d[2],t=t,cpu=cpu,**raw,**effects))
    indexed(vals,'layout','t','cpu')
    for (cond,t,cpu),v in sorted(group(vals,'condition','t','cpu').items()):
        pair=indexed(v,'placement')
        require(set(pair)=={'n','s'})
        n=pair['n'];s=pair['s']
        require(n['u']==s['u'],cond,t,cpu,'different denominators')
        x,y=n['X'],s['X']
        P=I=None
        if x is not None and y is not None:
            P=(x-y)/2;I=(x+y)/2
            require((P+I,I-P)==(x,y))
        cross.append(dict(condition=cond,t=t,cpu=cpu,Xn=x,Xs=y,page=P,device=I,
             **{'class'+str(tol):contrast(x,y,tol) for tol in TOLS}))
    return vals,cross

def generate():
    audit=verify_pages(load('44B/npu_pages.csv'))
    emit('44B/逐页解码检查.csv',audit)
    meta=load('44B/layouts.csv')
    require(set(indexed(meta,'layout'))==set(LAYOUTS))
    require(len({z['cpu0_program_sha256'] for z in meta})==1)
    require(len({z['cpu0_map_sha256'] for z in meta})==2)
    require(all(int(q['cpu0_pages'])==1024 for q in meta))
    for c in 'SH':
        require(len({z['cpu0_map_sha256'] for z in meta if z['layout'][0]==c})==1)
    groups=load('44B/paired.csv')
    vals,cross=exchange(groups)
    require(set(indexed(vals,'layout','t','cpu'))==set(it.product(LAYOUTS,(1500,6500),range(4))))
    for k,v in group(vals,'t','cpu').items():
        for c in 'SH':require(len({z['u'] for z in v if z['layout'][0]==c})==1)
    emit('44B/按放置方向逐核收益.csv',map(floatrow,vals))
    emit('44B/地址与编号分解.csv',map(floatrow,cross))
    print('Layouts',len(audit),'physical pages',len(audit)*COUNT*2,'paired effects',len(vals),'exchanges',len(cross))
    return vals,cross

def tests():
    require(dec(0)==(0,0,0,0) and dec(4096)==(0,0,0,4096))
    require(dec(8192)==(0,1,0,0) and dec(65536)==(1,0,0,0) and dec(131072)==(0,0,1,0))
    require(contrast(Fraction(1,100),Fraction(-1,50),1)=='indistinct')
    require(contrast(Fraction(2,100),Fraction(-1,50),1)=='follows_P')
    require(contrast(-1,-1,1)=='id1' and contrast(-1,1,1)=='follows_Q')
    tests=[]
    for layout in LAYOUTS:
        for n in (0,1):
            for j in range(17):
                q=n^(layout[2]=='s')
                bank=int(q and layout[1]=='D')
                row=j+17*int(q and layout[1]!='R')
                a=address(0,bank,row,q*PAGE)
                tests.append(dict(layout=layout,npu=str(n),page=str(j),pa=str(a),rank='0',bank=str(bank),row=str(row),offset=str(q*PAGE)))
    require(len(verify_pages(tests))==12)
    tests[0]['pa']=tests[1]['pa']
    try:verify_pages(tests)
    except ValueError:pass
    else:raise AssertionError('missed address tamper')
    print('17-page ring mapping, two-tenant non-alias and label-swap tests passed.')
if __name__=='__main__':tests()
