from pathlib import Path
import shutil,difflib
here=Path(__file__).resolve().parent
a=here.parent/'5.4C'
b=here.parent/'5.5'
(here/'upstream').mkdir(exist_ok=True)
for n in ['direction_driver.py','probe_reference.py','archive_io.py','run.py','launch.sh','upstream/calibration.csv','schedule.py','address_layout.py']:
 shutil.copyfile(b/n,here/n)
for n in ['address_layout','schedule']:
 (here/('single_'+n+'.py')).write_text((a/(n+'.py')).read_text().replace('from schedule import bank_list','from single_schedule import bank_list'))
def edit(f,repls):
 before=x=(b/f).read_text()
 for old,new in repls:
  assert old in x,old
  x=x.replace(old,new)
 (here/f).write_text(x)
 (here/(f+'.diff')).write_text(''.join(difflib.unified_diff(before.splitlines(True),x.splitlines(True),'5.5/'+f,'5.6/'+f)))
edit('system_direction.py',[
 ('from schedule import LAYOUTS, SCENES, target_times','from schedule import LAYOUTS, SCENES, target_times\nimport single_schedule, single_address_layout\nLAYOUTS=LAYOUTS+single_schedule.LAYOUTS'),
 ('if (args.dynamic_epoch_ns != 30000000','if (args.dynamic_epoch_ns not in (25000000,30000000)'),
 ('choices=(50, 300)','choices=(50, 300, 430)'),
 ('(500,300) or','(500,300) or (args.dynamic_phase_us,args.blind_first_cpu3_us)==(500,430) or'),
 ('"rr40","once40"','"rr40","once40","replay40"'),
 ('if index==0:command','if index==0 and args.layout in SCENES:command'),
 ('trial_pool_pages=POOL_PAGES','trial_pool_pages=(POOL_PAGES if args.layout in SCENES else single_address_layout.POOL_PAGES)'),
 ('maps = configure(args.layout','maps = (configure if args.layout in SCENES else single_address_layout.configure)(args.layout'),
 ('if cpu == 3 else 50','if cpu == 3 else (180 if args.blind_first_cpu3_us==430 else 50)')])
edit('bank_control.py',[("'once40','p40'","'once40','replay40','p40'"),("bool(plan)==(self.kind=='pm')","bool(plan)==(self.kind=='replay')"),("    high=s!=", "    if kind=='replay':gate=j in pm\n    high=s!=")])
