"""Build the native audit from tested 5.5 components in a private directory only."""
from pathlib import Path
import difflib
b=Path('../5.5')
def cp(n,repls=(),dest=None):
 raw=s=(b/n).read_text()
 for k,v in repls:
    assert k in s,(n,k)
    s=s.replace(k,v)
 p=Path(dest or n)
 p.write_text(s)
 if s!=raw:Path('logs/'+p.name+'.diff').write_text(''.join(difflib.unified_diff(raw.splitlines(True),s.splitlines(True),'5.5/'+n,'5.6/'+p.name)))
cp('native_support.py')
cp('engineering/parse_trace.py',dest='trace_parser.py')
cp('audit_native.py',[
('from plan import BATCH, BINARY, BLIND, CAL_OLD, EPOCH, ONLINE, REGULAR, T, US, arguments, historical','from analysis_plan import *'),
('case.phase if case.layout=="sync" else 300 if case.layout=="A" and cpu==3 else 50','case.first3_us if cpu==3 else case.first1_us'),
('case.phase','500'),
('def cfg_check_cpu0(run,case):','def cfg_check_cpu0(run,case):\n    if case.version<=2:return len(config(run/"config.ini")["system.cpu0.workload"]["cmd"].split())==1'),
('case.addr','case.layout'),('assert cmd==expect','if case.group=="R":expect[2]=str(PREV/"system_direction.py")\n    assert cmd==expect')])
cp('gate_audit.py',[('from plan import US,EPOCH,ACTIVE','from analysis_plan import US,EPOCH,ACTIVE'),('    planned=[]',"""    planned=[]
    if mode=="replay":
        origin=c.reference
        bits=[int(r["on"]) for r in map(json.loads,(origin/"bank_decisions.jsonl").read_text().splitlines())]
        assert len(bits)==395
        planned=[6+i for i in range(395) if bits[(i-int(c.role[5:]))%395]]"""),("            hi=int(S", "            if mode=='replay':gate=int(j in planned)\n            hi=int(S")])
cp('service.py',[('from plan import *','from analysis_plan import *'),('target_times(c.addr)','(target_times(c.layout) if c.version>=3 else ())'),('assert len(pg)==2048','assert len(pg)==(2048 if c.version>=3 else 1024)'),('if which==i%2:',"""if c.version==3:
                assert which==0
                if tick<=t0:out['previous_select']=tick
                elif not out['first_select']:out.update(first_select=tick,first_entry=entry,first_command=cmd,first_ready=enddata,first_pa=addr,first_idx=ix,bank=bank,row=row)
                continue
            if which==i%2:"""),('ph[i%2]>0','ph[i%2 if c.version==4 else 0]>0'),("table(dst/'chain_checks.csv',evidence)","table(dst/'chain_checks.csv',evidence, list(evidence[0]) if evidence else ['case','event'])")])
cp('audit.py',[('from plan import *','from analysis_plan import *'),('from run import official','from analysis_plan import official'),('from engineering.parse_trace import parse','from trace_parser import parse'),('    run=official(c)',"""    global EPOCH
    import service,gate_audit
    EPOCH=audit_native.EPOCH=gate_audit.EPOCH=service.EPOCH=c.epoch_ms*1000*US
    run=official(c)"""),('    p,q,cpu=addresses(c.addr',"""    if c.version<=2:from single_address_layout import addresses
    p,q,cpu=addresses(c.layout"""),('c.addr','c.layout'),('==2082','==34+1024*(1+(c.version>=3))'),('result=result_rows(c,run,points,native,meta,log)',"""result=result_rows(c,run if c.group!='R' else BATCH/'ref'/c.name,points,native,meta,log)
    if c.group=='R':result['path']=os.path.relpath(run,BATCH)""")])
cp('base_scores.py',[('from plan import *','from analysis_plan import *'),('from run import official','from analysis_plan import official'),('    a=load(output(c)',"""    EPOCH=c.epoch_ms*1000*US
    a=load(output(c)"""),('c.addr','c.layout'),('phase_us=c.phase','phase_us=500')])
