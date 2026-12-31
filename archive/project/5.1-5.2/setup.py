"""Generate the isolated system entry and preserve exact parent diffs."""
from pathlib import Path
import difflib,shutil
old=Path('../4.4C')
for name in ['address_layout.py','schedule.py','probe_reference.py','archive_io.py','native_support.py','run.py']:
 shutil.copyfile(old/name,name)
s=(old/'system_direction.py').read_text()
s=s.replace('choices=("one0","one1","alt","both","bank","active","neutral","probe")','choices=("one0","one1","alt","force")').replace('    args = parser.parse_args()', '''    parser.add_argument("--block-us",type=int,choices=(4,8),default=4)
    args = parser.parse_args()''')
s=s.replace('not in (24,28,32,36,40)','not in range(24,49)').replace('(500,300)','(500,300) or (args.dynamic_phase_us,args.blind_first_cpu3_us) in ((100,50),(500,50))').replace('args.budget_period==24','args.budget_period==(28 if args.direction_mode=="force" else 40)').replace('registered 4.4C','registered 5.1+5.2')
s=s.replace('            trace=functional,','            trace=functional, request_trace_tiles=10,')
s=s.replace('online_mode=args.direction_mode,','online_mode=args.direction_mode, block_us=args.block_us,')
Path("system_direction.py").write_text(s)
s=(old/'audit_native.py').read_text().replace('==str(int(case.mode[5:]) if case.mode.startswith("fixed") else 24)','==str(case.period)')
s=s[:s.index('def action_feedback')] + s[s.index('def verify_dram_and_sources'):s.index('def validate(')]
Path("audit_native.py").write_text(s)
for name in ['system_direction.py','audit_native.py','plan.py','direction_driver.py']:
 Path(name+'.diff').write_text(''.join(difflib.unified_diff((old/name).read_text().splitlines(True),Path(name).read_text().splitlines(True),'4.4C/'+name,'5.1-5.2/'+name)))
