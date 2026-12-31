from audit import *
from native_support import csv_rows
from base_scores import score
from fractions import Fraction

def sweep(stage):
    rows=[];refs=[];control=[]
    for scene in LAYOUTS:
        if scene[0] not in dict(A='C',B='M',C='HT')[stage]:continue
        base=Case(scene,'cpu-only')
        first,second,code=SCENES[scene]
        t=target_times(scene)[0]
        for mode in modes(scene):
            c=Case(scene,mode);p=official(c)
            assert p and load(p/'receipt.json')['exit']==0
            dst=output(c);a=load(dst/'audit.json')
            r,mask=score(c,base)
            assert a['intervals_checked']==400
            trace=load(dst/'service_receipt.json')
            assert trace['matched_windows']==400
            act=csv_rows(dst/'execution.csv')
            bank=[x for x in csv_rows(dst/'service.csv')]
            marks=csv_rows(dst/'chain_checks.csv')
            assert len(marks)==2 and all(int(m['first_select'])>int(m['t0_ps']) for m in marks)
            mp=load(p/'mapping.json')
            pages=mp['cpu_pages'];assert len(set(pages))==2048
            sets=[set(z>>17 for z in pages[i:i+1024]) for i in (0,1024)]
            assert list(map(len,sets))==[512]*2 and sets[0].isdisjoint(sets[1])
            assert not set(z>>17 for dev in mp['npu_pages'] for z in dev).intersection(set.union(*sets))
            for i,typ in enumerate((first,second)):
                assert Counter((z>>13)&15 for z in pages[i*1024:(i+1)*1024])==({0:512,1:512} if typ=='B' else {int(typ[-1]):1024})
            for i,typ in enumerate((first,second,first)):
                chain=i%2;u=[x for x in bank if (int(x['chain'+str(chain)]) and not int(x['chain'+str(1-chain)])) and
                    sum(int(x['j'])*100*US+EPOCH>int(m['t0_ps']) for m in marks)==i]
                assert len(u)>40
                n=[sum(int(x['b'+str(b)]) for x in u) for b in (0,1)]
                cells=sum(int(x['other']) for x in u)
                if typ=='B':assert min(n)>cells
                else:assert n[1-int(typ[-1])]<=cells
                control.append(dict(case=c.name,phase=i+1,chain=chain,layout=typ,pure=len(u),b0=n[0],b1=n[1],other=cells))
            rows.append(dict(case=c.name,attempt=p.name,segments=400,role=c.role,valid_markers=len(marks),
                        count1=trace['chain_by_phase'][0]['0'],count2=trace['chain_by_phase'][1]['1'],count3=trace['chain_by_phase'][2]['0'],
                        gates=a['gate_windows'],toggles=a['changes'],pulses=a['pulses'],low=r['low_slices'],pass40=r['pass40']))
        if 'once40' not in modes(scene):continue
        once,per=[Case(scene,m) for m in ('once40','p40')]
        def get(c,f):
            with open_raw(official(c),f+'.jsonl') as o:return [json.loads(x) for x in o]
        ex,ey=[csv_rows(output(c)/'execution.csv') for c in (once,per)]
        same=int(next((n for n,(a,b) in enumerate(zip(ex,ey)) if a['gate']!=b['gate']),400))
        n=min(same,t//100)
        vx,vy=[get(c,'probe') for c in (once,per)]
        assert vx[:n]==vy[:n]
        for key in ['cpu','gate','memory','banks','stream','npu']:
            assert vx[n][key]==vy[n][key],(scene,n,key)
        assert get(once,'bank_decisions')[0]==get(per,'bank_decisions')[0]
        fx,fy=[csv_rows(output(c)/'chain_checks.csv') for c in (once,per)]
        assert same<t//100+1 or fx[0]['t0_ps']==fy[0]['t0_ps']
        refs.append(dict(scenario=scene,case1=once.name,case2=per.name,first_choice=ex[5]['gate'],
                    target_us=t,common_actions=same,verified_through_us=n*100,marker_equal=int(fx[0]['t0_ps']==fy[0]['t0_ps']),errors=0))
    assert len(rows)==dict(A=9,B=28,C=24)[stage]
    table(BATCH/('phase'+stage+'.csv'),rows)
    table(BATCH/('banks'+stage+'.csv'),control)
    if refs:table(BATCH/('prefix'+stage+'.csv'),refs)
    (BATCH/('phase'+stage+'.pass')).write_text(now()+'\n')
    print(stage,now(),'complete',len(rows),'matched pairs',len(refs))
if __name__=='__main__':sweep(sys.argv[1])
