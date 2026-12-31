"""Independent post-hoc exposure ledger for two-core inputs, from actual 4us edge samples."""
from contrastE import *
from offlineE import keyed
S=keyed(T/'summary.csv')
refs=keyed('references.csv')
def trace(name):
    root=Path(refs[name]['path'] if name in refs else S[name]['run'])
    with gzip.open(root/'edges.jsonl.gz','rt') as f:records=[json.loads(line) for line in f]
    assert len(records)==10001
    for a,b in zip(records,records[1:]):
        t,g,mask,_,_,p=a;u,h=b[:2]
        assert u==t+4 and p==40 and g[4]==30000000000+t*1000000+40000 and mask==h[1]
        delta=[y-x for x,y in zip(g,h)]
        assert delta[6]==100==sum(delta[7:10]) and sum(delta[18:22])==delta[7]
        assert not delta[9] or mask in (1,2)
        for i in range(2):
            if mask==1<<i:assert not delta[18+i]
        yield dict(t=t,mask=mask,slot=g[4],blocked=delta[9],natural=delta[8],n0=delta[18],n1=delta[19],video=sum(delta[20:22]))
windows=list(rows(T/'dual_comparison.csv'));inc=[];events=[]
with gzip.open(T/'edge_comparison.csv.gz','xt',newline='',compresslevel=5) as f:
    writer=None
    for name,w in groupby(windows,lambda z:z['input']):
        w=list(w);assert len(w)==400
        a=name+'-Zero20';b=name+'-Multi12'
        pair=list(zip(trace(a),trace(b),strict=True))
        for i,(o,n) in enumerate(pair):
            assert o['t']==n['t']==i*4
            for prefix,x in [('old_',o),('new_',n)]:
                level=int(w[i//25][prefix+'width'])
                assert x['mask']==(1<<(i//5%2) if (i%5)*4<level else 0)
            line=dict(input=name,slice=i//25+1,**{'old_'+k:v for k,v in o.items()},**{'new_'+k:v for k,v in n.items()})
            if writer is None:writer=csv.DictWriter(f,fieldnames=line,lineterminator='\n');writer.writeheader()
            writer.writerow(line)
        diff=[i for i,(o,n) in enumerate(pair) if o['mask']!=n['mask']]
        svc=[i for i,(o,n) in enumerate(pair) if any(o[k]!=n[k] for k in ('blocked','n0','n1','video','natural'))]
        if diff:assert not svc or min(svc)>=min(diff)
        else:assert not svc
        for i,which in enumerate([a,b]):
            v=[z[i] for z in pair]
            for k,k2 in [('n0','npu0_requests'),('n1','npu1_requests'),('blocked','gate_idle'),('natural','natural_idle')]:
                assert sumi(v,k)==int(S[which][k2])
        inc.append(dict(input=name,mask_diff_4us=len(diff),service_diff_4us=len(svc),mask_first_us=4*diff[0] if diff else NA,
                service_start_us=4*svc[0] if svc else NA,service_end_us=4*svc[0]+4 if svc else NA,
                extra_blocked_same_bins=sum(pair[i][1]['blocked']-pair[i][0]['blocked'] for i in diff),
                extra_blocked_all=int(S[b]['gate_idle'])-int(S[a]['gate_idle'])))
        if diff:
            for i in range(max(0,min(diff)-3),min(len(pair),min(diff)+8)):
                events.append(dict(input=name,**{prefix+k:v for prefix,dct in zip(['zero20_','multi12_'],pair[i]) for k,v in dct.items()}))
write('edge_effect',inc)
if events:write('edge_zoom',events)
print('PASS actual dual edge reads',len(inc)*2*10001)
