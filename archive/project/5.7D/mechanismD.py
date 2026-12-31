"""Trace the very first divergence under a same-input common prefix. Never run gem5."""
from contrastD import *
import contrastD as c
from offlineD import keyed
def reduce_case(S):
    data=defaultdict(dict); signals=defaultdict(dict)
    cases=[];firsts=[]
    for name,w in c.groups():
        s=S[name];role=s['role'];key=s['input']
        if role not in ['P12','P16','P20','Boost','Zero12','Joint','Zero20']:continue
        assert len(w)==400
        fields=['slots','grants','blocked','isp','display','npu0','npu1','tiles0','tiles1','mask']+[f'bank{i}' for i in range(6)]+[f'cpu{i}_{f}' for i in range(4) for f in ('inst','cycles','targets','target_ticks')]
        seq=[hashlib.sha256('|'.join(t[z] for z in fields).encode()).digest() for t in w]
        data[key][role]=(tuple(int(r['width']) for r in w),seq)
        last={}
        for a,b in zip(w[4:],w[5:]):
            i=int(a['slice'])
            matched=int(b['matched'])
            rec=[int(b[k]) for k in ['width','matched','dense','quiet']]
            t=[int(a[k]) for k in ['reads0','targets0','cpu0_inst','reads2','targets2','cpu2_inst']]
            last[i]=[a['P'],*rec,*t,b['first_block_tick'],b['mask']]
        signals[key][role]=last
    for key,q in data.items():
        for a,b in [('Joint','Zero12'),('Boost','Zero12'),('Zero12','Zero20'),('P12','P16'),('P16','P20'),('Zero20','P20')]:
            if b not in q or a not in q:continue
            wx,hx=q[a];wy,hy=q[b]
            idx=[k for k in range(400) if wx[k]!=wy[k]]
            k=idx[0] if idx else 400
            assert k>=5 and hx[:k]==hy[:k],(key,a,b,k)
            cases.append(dict(input=key,ref=a,candidate=b,same_prefix=k,different_widths=len(idx),
               changed_raw_windows=sum(x!=y for x,y in zip(hx,hy)),raw_keys=len(fields),prefix_sha256=hashlib.sha256(b''.join(hx[:k])).hexdigest()))
            if idx:
                for role in [a,b]:
                    r=signals[key][role][k]
                    old=signals[key][a][k]
                    assert r[0]==old[0] and r[2]==old[2] and r[5:11]==old[5:11]
                    firsts.append(dict(input=key,ref=a,candidate=b,sampled=k,applied=k+1,role=role,**dict(zip(
                       'P width matched dense quiet r0 h0 inst0 r2 h2 inst2 first_block_tick action_low_mask'.split(),r))))
    write('same_prefix',cases);write('first_difference',firsts)
    return cases
def phase_stat(S):
    trans=list(rows(T/'transitions.csv'));rolecols=['Joint','Boost','Zero12','Zero20']
    results=[]
    for role in rolecols:
        for state in ('compute','stream'):
            for stage in ('all','D200','D375','D800','R375'):
                f=[x for x in trans if x['role']==role and x['state']==state and (stage=='all' or S[x['case']]['program']==stage)]
                if not f:continue
                xs=[float(x['lat_us']) for x in f if x['status']=='entered']
                obs=[float(x['wit_us']) for x in f if x['wit_us']!='NA']
                results.append(dict(role=role,state=state,program=stage,times=len(f),already=sum(x['status']=='already' for x in f),entered=len(xs),
                  absent=sum(x['status']=='absent' for x in f),wit=len(obs),median_us=median(xs) if xs else NA,minimum=min(xs,default=NA),
                  maximum=max(xs,default=NA),median_wit_us=median(obs) if obs else NA,max_wit_us=max(obs,default=NA),
                  changes=sumi(f,'flips'),depart=sumi(f,'depart')))
    write('transition_groups',results)
    ph=list(rows(T/'phase.csv'));combined=[]
    for role in rolecols:
        for st in ('compute','stream','mixed'):
            a=[r for r in ph if r['role']==role and r['state']==st]
            assert len(a)==8
            combined.append(dict(role=role,state=st,inputs=len(a),**{k:sumi(a,k) for k in 'n low low0 w0 w4 w12 w20 npu0 npu1 blocked tiles0 tiles1 work_stores work_IntMult'.split()}))
    write('phase_groups',combined)
def main():
    s=keyed(T/'summary.csv')
    assert len(s)==280
    test=reduce_case(s);print('PASS matched prefixes',len(test))
    phase_stat(s)
if __name__=='__main__':main()
