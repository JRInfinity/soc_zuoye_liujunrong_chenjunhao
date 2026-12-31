from pathlib import Path
import difflib
opts='"zero12","zero20","p1640","p2040"'
diff=[]
def put(src,dst,edits):
    orig=s=Path(src).read_text()
    for a,b in edits:
        assert a in s,(src,a)
        s=s.replace(a,b)
    with open(dst,'x') as f:f.write(s)
    diff.extend(difflib.unified_diff(orig.splitlines(True),s.splitlines(True),src,dst))
put('activity_control.py','activity_control_d.py',[
 ('SOC57B.', 'SOC57D development.'),('    matched=quiet=dense=0','    assert mode in ('+opts+') and len(recent)==len(rs)==4\n    matched=quiet=dense=0'),
 ('        assert min(r,h,inst)>=0','        assert all(type(x) is int and x>=0 for x in (r,h,inst)), "incomplete or invalid snapshot"'),
 ('if (r==0 and h==0) or (32<=r<800 and 32<=h<1024 and 1000*r<=24*inst):','if r==0 and h==0:'),
 ("    elif mode=='p840': width=8","    elif mode=='p1640': width=16"),
 ("    elif mode=='p1240': width=12","    elif mode=='p2040': width=20"),
 ("    elif dense and mode in ('boost40','joint40'): width=12","    elif dense: width=20 if mode=='zero20' else 12"),
 ("    elif matched and matched==quiet and mode in ('relax40','joint40'): width=0","    elif matched and matched==quiet: width=0"),
 ("'p840','p1240','relax40','boost40','joint40'",opts)])
put('activity_driver.py','activity_driver_d.py',[
 ('5.7B','5.7D'),('from activity_control import','from activity_control_d import'),('"p840", "p1240", "relax40", "boost40", "joint40"',opts),
 ('(0, 4, 8, 12)','(0, 4, 12, 16, 20)'),('t + 12, t + 20','t + 12, t + 16, t + 20'),
 ('and t % 20 in (4, 8, 12)\n                           and t % 20 <=','and ((t-1) % 20 + 1) <='),
 ('who = (t // 20) % 2','who = ((t-1) // 20) % 2')])
for orig,new in [('system_activity_c.py','system_activity_d.py'),('system_activity.py','system_activity_heavy.py')]:
    put(orig,new,[('from activity_driver import','from activity_driver_d import'),('"p840","p1240","relax40","boost40","joint40"',opts),
    ('args.budget_period==int(args.direction_mode[-2:])','args.budget_period==40'),('activity_control.Observer','activity_control_d.Observer')])
Path('control.diff').write_text(''.join(diff))
