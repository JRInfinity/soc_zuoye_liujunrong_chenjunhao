from plan import *
from pm_schedule import make
import sys,os,hashlib,platform,difflib,subprocess,shutil
from bank_control import *
from archive_io import now,digest
from native_support import table
from run import official
from campaign import check_firmware
def tests():
    records=[]
    for n in range(41):
        p=make(n);assert len(p)==n and len(set((j-6)//10 for j in p))==n
        assert all(6+i*395//n<=j<6+(i+1)*395//n for i,j in enumerate(p)) and all(y-x>=5 for x,y in zip(p,p[1:]))
        records.append(dict(n=n,windows='|'.join(map(str,p))))
    table(BATCH/'pm_design.csv',records)
    t=lambda j,p,s,prev=0,last=0,num=0:transition('ps',j,p,s,prev,last,num,())
    assert t(6,Q(17,20),Q(28,25))['on']==t(6,Q(17,20),Q(28,25))['pulse']==0
    assert t(6,None,None,1)['on']==1 and t(6,None,None,1)['reason']=='missing'
    assert t(6,1,2)['pulse'] and t(6,1,2)['on']
    assert t(15,1,2,1,6,1)['reason']=='block' and t(16,1,2,1,12,1)['reason']=='spacing'
    assert t(16,1,2,1,11,1)['pulse'] and t(396,1,2,0,386,39)['pulse']
    assert t(400,1,2,1,396,40)['cap']
    for n in (31,32):
        p,s,z=score([[n]+[0]*15 for i in range(6)],[[n,n*999999] for i in range(4)],calibration())
        assert (p==1)==(s!=None)==(n==32)
    assert [mask_at(True,x) for x in (500,504,520,600)]==[2,0,1,1]
    assert len(set(c.name for c in all_cases()))==62
    assert sum(bool(historical(c)) for c in all_cases())==20
    assert len(mains())==60
    (BATCH/'unit.json').write_text(json.dumps(dict(at=now(),PM_N='0..40',thresholds='PASS',cooldown='PASS',absent='PASS',roles=60)))
def freeze():
    ROOT.mkdir(exist_ok=True)
    assert not list((BATCH/'runs').glob('*/*'))
    tests()
    files=['PROTOCOL.md','pm_design.csv','new_binary.txt','plan.py','system_direction.py','direction_driver.py','bank_control.py','pm_schedule.py','probe_reference.py','address_layout.py','schedule.py','run.py','archive_io.py','campaign.py','launch.sh','upstream/calibration.csv','upstream/calibration_raw.csv','freeze.py']
    files+=['inputs/'+x.name for x in sorted((BATCH/'inputs').glob('*'))]
    sources=[BINARY,PROJECT/'check_run.py']
    for c in mains():
        if c.mode in EXTRA:continue
        check_firmware(c)
        a=arguments(c,ROOT)
        for flag in ('--binary','--binary-second','--cpu0-binary','--input','--input-second'):
            sources.append(Path(a[a.index(flag)+1]))
    assert digest(BINARY)[1]=='b86ea0f22313dd296135a7c794b90eb2369fb31c45849d2955b812a431941a9e'
    (BATCH/'frozen_inputs.sha256').write_text(''.join(digest(Path(p))[1]+'  '+str(p)+'\n' for p in files+sorted(set(sources))))
    table(BATCH/'manifest.csv',[dict(case=c.name,**asdict(c),base=c.period,input=c.input,u=c.base_case,reference=str(historical(c) or '')) for c in all_cases()])
    BATCH / 'environment.txt'.write_text("Build metadata omitted.\n", encoding="utf-8")
    print(now(),ROOT,'PASS',len(files),len(set(sources)))
if __name__=='__main__':freeze()
