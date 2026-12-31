from plan import *
from archive_io import now,digest
from native_support import table,csv_rows
from bank_control import *
import hashlib,statistics,sys,difflib
from fractions import Fraction as F
ROOT.mkdir(exist_ok=True)
def unit():
    def vectors(x,y,r=100):
        return [[x,y,r-x-y]+[0]*13]+[[0]*16 for _ in range(3)]+[[100]+[0]*15,[0,100]+[0]*14]
    seen=[]
    def test(name,ok):
        assert ok,name
        seen.append(name)
    for mode,q in [('prr80',80),('prr',85),('pd',85),('prr90',90)]:
        for delta_p in (-1,0,1):
            test(mode+str(q+delta_p),decide(vectors(q+delta_p,0),mode,1)['on']==(delta_p>0))
    for k in (49,50,51):test('A'+str(k),decide(vectors(k,0),'arr',0)['on']==(k>=50))
    for j in (-26,-25,25,26):
        test('D'+str(j),decide(vectors(max(0,j),max(0,-j)),'pd',0)['direction']==('0' if j>25 else '1' if j<-25 else 'a'))
    v=vectors(90,10);v[1]=[0,100]+[0]*14
    test('opposing vote',decide(v,'pd',0)['action']=='rr')
    for n in (31,32):test('CPU minimum '+str(n),decide(vectors(n,0,n),'pd',0)['valid']==int(n==32))
    for j in (0,4,5):
        v=vectors(100,0);v[j]=[0]*16
        for previous in (0,1):
            r=decide(v,'pd',previous)
            test('invalid '+str(j)+' '+str(previous),r['valid']==0 and r['action']==('rr' if previous else 'off'))
    v=vectors(50,50);v[1]=[80,0,20]+[0]*13
    test('same core P',decide(v,'prr',0)['P']=='4/5')
    test('global RR boundary',[mask_at('rr',x) for x in (0,4,20,24,500,504,520,600)]==[1,0,2,0,2,0,1,1])
    test('null/on',mask_at('off',0)==0 and mask_at('0',500)==1 and mask_at('1',500)==2)
    (BATCH/'unit.json').write_text(json.dumps(dict(t=now(),checks=seen),indent=2))
    print('unit',len(seen),'OK')
def diagnostic():
    summary=[];trace=[];refs=[]
    for a in LAYOUTS:
        f=OLD/'analysis'/('e75'+a+'-fixed40')/'attempt-01/overlap_100us.csv'
        path=f.relative_to(OLD).as_posix();idx=next(r for r in csv_rows(OLD/'delivery/batch/contents.csv') if r['path']==path)
        assert digest(f)==(int(idx['bytes']),idx['sha256']);refs.append(idx)
        x=csv_rows(f);assert len(x)==400
        vs=[[list(map(int,l[k].split('|'))) for k in ('c0','c1','c2','c3','n0','n1')] for l in x]
        for width in (1,5):
            block=[]
            for j in range(5,400):
                v=[[sum(s) for s in zip(*items)] for items in zip(*vs[j-width:j])]
                r=decide(v,'pd',False)
                block.append(dict(addr=a,width=width,t_us=j*100,valid=r['valid'],A=r['A'],P=r['P'],D0=r['D'][0],
                    v0=r['v0'],v1=r['v1'],counts='|'.join(map(str,r['n']))))
            trace.extend(block)
            for sig,Q0 in [('A',F(1,4)),('P',F(4,5)),('P',F(17,20)),('P',F(9,10))]:
                z=[F(q[sig]) if q[sig]!='NA' else None for q in block]
                vals=[float(q) for q in z if q is not None]
                trig=[int(q>=Q0 if sig=='A' else q>Q0) if q is not None else None for q in z]
                summary.append(dict(addr=a,width=width,signal=sig,threshold=float(Q0),n=len(z),valid=len(vals),minimum=min(vals),maximum=max(vals),mean=statistics.mean(vals),std=statistics.pstdev(vals),
                      eligible_core_samples=sum(q['valid'].bit_count() for q in block),positive=trig.count(1),crossings=sum(x!=y for x,y in zip(trig,trig[1:]) if None not in (x,y))))
    table(BATCH/'old_references.csv',refs);table(BATCH/'diagnostic.csv',summary);table(BATCH/'diagnostic_points.csv',trace)
    print('pre-run fixed40 diagnostic',len(summary),len(trace),now())
def freeze():
    assert digest(BATCH/'PROTOCOL.md')[1]=='16f38d180c767068da28cfbe5807a95d97694af7ae6810d90c7a479a61deb2a8'
    assert digest(BINARY)[1]=='b86ea0f22313dd296135a7c794b90eb2369fb31c45849d2955b812a431941a9e'
    files=[BATCH/p for p in ['PROTOCOL.md','system_direction.py','bank_control.py','direction_driver.py','probe_reference.py','schedule.py','address_layout.py','plan.py','campaign.py','run.py','archive_io.py','prepare.py','manifest.csv','unit.json','diagnostic.csv','diagnostic_points.csv']]
    files.append(BINARY);arg=arguments(mains()[0],ROOT)
    files.extend(Path(arg[arg.index(k)+1]) for k in ('--binary','--binary-second','--cpu0-binary','--input','--input-second'))
    for a in LAYOUTS:files.append(OLD/'runs'/('e75'+a+'-fixed40')/'attempt-01/command.txt')
    path=BATCH/'frozen_inputs.sha256'
    with path.open('x') as fp:fp.write(''.join(digest(x)[1]+'  '+str(x)+'\n' for x in files))
    print('frozen',len(files),now())
if __name__=='__main__':
    assert not (BATCH/'frozen_inputs.sha256').exists()
    table(BATCH/'manifest.csv',[dict(case=c.name,**asdict(c),base_case=c.base_case,period=c.period,group=c.input,old=int(bool(historical(c)))) for c in mains()])
    assert len(mains())==45 and len(probes())==5 and sum(bool(historical(c)) for c in mains())==16
    unit();diagnostic();freeze()
