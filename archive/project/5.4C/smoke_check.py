from plan import *
from audit import *
from archive_io import now
records=[]
for i,c in enumerate(probes()):
    r=load(output(c)/'audit.json')
    print(c.name,{k:r[k] for k in ('gate_windows','gate_idle','changes','pulses','exposure','recoveries','same_tick')})
    assert r['intervals_checked']==20
    assert r['gate_windows']==(15 if i==0 else 0) and (r['gate_idle']>0)==(i==0)
    assert r['pulses']>0 and r['recoveries']>0 and r['exposure']==r['pulses']*(1-i)
    records.append({k:r[k] for k in ('case','gate_windows','gate_idle','pulses','rejected','exposure','recoveries','same_tick')})
table(BATCH/'smoke.csv',records)
(BATCH/'smoke.pass').write_text(now()+'\n')
