from plan import *
from native_support import table
from archive_io import digest,now
import shutil,sys
from bank_control import transition,mask_at,Q
D=BATCH
def verify():
    for pos in range(2000):
        assert mask_at(True,20*pos)==1<<(pos%2) and not mask_at(True,20*pos+4)
    for p in (None,Q(17,20),Q(9,10)):
        for mode in ('p','ps','once','rr'):
            for j in (6,7,16,400):
                for g in (0,1):
                    r=transition(mode,j,p,None,g,0,0,())
                    assert not r['pulse'] and r['on']==(g if p==None or mode=='rr' or (mode=='once' and j!=6) else int(20*p>17))
    for j,last,used,x in [(6,0,0,1),(8,6,1,0),(16,12,1,0),(16,11,1,1),(396,391,39,1),(398,392,40,0)]:
        assert transition('ps',j,None,Q(113,100),0,last,used,())['pulse']==x
        assert not transition('ps',j,None,Q(28,25),0,last,used,())['pulse']
    assert len(mains())==len(set(c.name for c in mains()))==61
    assert sum(c.mode=='cpu-only' for c in mains())==11
    assert [sum(c.input[0] in keys for c in mains()) for keys in ['C','M','HT']]==[9,28,24]
    (D/'unit.json').write_text(json.dumps(dict(t=now(),gate=2000,thresholds=True,missing=True,cap=True,manifest=True)))
    table(D/'manifest.csv',[dict(case=c.name,scenario=c.addr,role=c.role,base=c.base_case,code=SCENES[c.addr][2],**asdict(c)) for c in all_cases()])
    paths=['PROTOCOL.md','new_binary.txt','plan.py','system_direction.py','direction_driver.py','bank_control.py','probe_reference.py','address_layout.py','schedule.py','run.py','archive_io.py','campaign.py','launch.sh','upstream/calibration.csv','upstream/calibration_raw.csv','freeze.py','mem_ctrl.cc','mem_ctrl.diff','instrument.py','build.sh','isolate.sh','manifest.csv']
    files=[D/x for x in paths]+[BINARY,OLD_BIN,ROOT/'gem5/src/mem/mem_ctrl.cc',PROJECT/'check_run.py']
    for flag in ['--binary','--binary-second','--cpu0-binary','--input','--input-second']:
        cmd=arguments(mains()[0],ROOT)
        src=Path(cmd[cmd.index(flag)+1]);tar=D/'inputs'/src.name
        if not tar.exists():shutil.copyfile(src,tar)
        assert src.read_bytes()==tar.read_bytes()
        files.extend([src,tar])
    with (D/'frozen_inputs.sha256').open('x') as out:
        for p in dict.fromkeys(files):
            n,h=digest(p)
            print(h+'  '+str(p.relative_to(D) if p.is_relative_to(D) else p),file=out)
    print('frozen',len(files),now())
if __name__=='__main__':verify()
