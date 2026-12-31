from pathlib import Path
import sys,gzip
for c in sys.argv[1:]:
    d=Path('runs',c,'attempt-01')
    if not (d/'stats.txt.gz').exists():continue
    with gzip.open(d/'stats.txt.gz','rt') as f:
        i=0; sample={}
        for row in f:
            if 'Begin Simulation Statistics' in row:sample={};i+=1
            if row.startswith(('system.l2cache.','system.mem_ctrl.','system.cpu0.dcache.')):
                k,n=row.split()[:2]
                if 'cpu0.data' in k and ('::cpu0.data' in k) and not any(s in k.lower() for s in ('lat','avg','rate','occup','total','time','overall','demand','bytes','count','bw')) or ('wrq' in k.lower() or 'forward' in k.lower() or 'mshrhit' in k.lower() and 'total' in k.lower()):sample[k]=n
            if 'End Simulation' in row and i in (2,400):
                print(c,i);print(*[k+' '+str(s) for k,s in sample.items() if s!='0'],sep='\n')
