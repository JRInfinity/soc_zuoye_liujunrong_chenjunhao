"""Single real control event, exact evidence for the classroom."""
from verify import get,data,bycase,R,Path,F
from native_support import table
def extract(c,phase=500):
    r=bycase('summary.csv')[c];run=Path(r['run']); dr=Path('analysis')/c/r['attempt']
    d=next(s for s in data(run/'bank_decisions.jsonl') if s['t']==phase)
    use=next(i for i in get(dr/'execution.csv') if int(i['start_us'])==phase)
    t,a,b=next(x for x in data(run/'first_block.jsonl') if x[0]==phase)
    edges=[(t,g,mask) for t,g,mask,*_ in data(run/'edges.jsonl') if phase<=t<=phase+100]
    assert a[9]==edges[0][1][9] and b[9]==a[9]+1 and b[0]==int(use['first_block_tick'])
    z=[]
    for j,src in enumerate(['cpu0.data','cpu1.data','cpu2.data','cpu3.data','npu0','npu1']):
        z.append(dict(case=c,from_us=phase-500,to_us=phase,src=src,rw='R' if j<4 else 'R+W',
            bank_counts='|'.join(str(n) for n in d['vectors'][j]),total=d['n'][j],
            A_i=d['Ai'][j] if j<4 else '',P_i=d['Pi'][j] if j<4 else '',D_i=d['D'][j] if j<4 else ''))
    def pt(label,g,mask):
        return dict(case=c,event=label,tick=g[0],roi_us=(g[0]-25_000_000_000)/1e6,before=g[1],after=mask,
            next_tick=g[4],slots=g[6],grants=g[7],natural=g[8],blocked=g[9],blocked0=g[14],blocked1=g[15],
            n0=g[18],n1=g[19],isp=g[20],display=g[21])
    trace=[pt('control' if t==phase else 'boundary' if t==phase+100 else 'cut',g,m) for t,g,m in edges]
    trace.extend([pt('last_before',a,a[1]),pt('first_block',b,b[1])]);trace.sort(key=lambda r:r['tick'])
    return z,trace
if __name__=='__main__':
    out=[];ts=[]
    for c in ['e75B1024_000-pd','e75B1024_000-prr','e75B000_1024-pd','e75B512_512-arr']:
        vec,t=extract(c);out.extend(vec);ts.extend(t)
    table(R/'decision_vectors.csv',out);table(R/'decision_ticks.csv',ts)
    print('Examples',len(out)//6,'rows',len(ts))
