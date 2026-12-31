from pathlib import Path
import gzip,json,struct,csv,sys,collections
R=Path(__file__).resolve().parent
def counters(d):
    series=[];counts={}
    with gzip.open(d/'stats.txt.gz','rb') as f:
        for s in f:
            if s.startswith((b'system.cpu0.dcache.',b'system.l2cache.')) and b'::cpu0.data ' in s:
                name=s.split()[0].decode()
                for cache,title in (('system.cpu0.dcache','l1'),('system.l2cache','l2')):
                    for suffix,kind in (('demandHits','hits'),('demandMisses','misses'),('demandAccesses','accesses')):
                        if name==cache+'.'+suffix+'::cpu0.data':counts[title+'_'+kind]=int(s.split()[1])
            elif b'End Simulation Statistics' in s:series.append(counts);counts={}
    return series
if __name__=='__main__':
    for name in sys.argv[1:]:
        a=counters(R/'runs'/name/'attempt-01');print(name,len(a),a[:2],a[-1])
