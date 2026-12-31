from pathlib import Path
import gzip,json,struct,collections,sys,re
R=Path.cwd()
for name in sys.argv[1:]:
    p=R/'runs'/name/'attempt-01'
    a=json.loads((p/'mapping.json').read_text())
    idx={v//4096:i for i,v in enumerate(a['cpu_pages'])}
    rank={v:k for k,v in enumerate(struct.unpack('<65536I',(R/'firmwareC/order_i.u32le').read_bytes()))}
    old=None;gaps=[]
    with gzip.open(p/'cpu0_service.bin.gz','rb') as f:
        for x in struct.iter_unpack('<8Q',f.read()):
            t=x[0];pa=x[4]
            if t<=30000000000 or pa//4096 not in idx: continue
            n=idx[pa//4096]*64+pa%4096//64
            if old is not None and rank[n]!=(old+1)%65536:gaps.append((t,(rank[n]-old-1)%65536,n))
            old=rank[n]
    print(name,len(gaps),gaps[:6])
    with gzip.open(p/'stats.txt.gz','rt') as f:
        for line in f:
            if 'End Simulation' in line:break
            if (line.startswith('system.cpu0.dcache.') or line.startswith('system.l2cache.') or line.startswith('system.mem_ctrl.')) and ('cpu0.data' in line or 'writeq' in line.lower() or 'forward' in line.lower()):print(*line.split()[:2])
