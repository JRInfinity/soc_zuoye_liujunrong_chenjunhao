from pathlib import Path
import difflib
with open('evidence/controller.diff','x') as f:
 for base in ('activity_control','activity_driver','system_activity'):
    old=Path(base+'_d.py')
    new=Path(base+'_e.py')
    s=old.read_text().replace('activity_driver_d','activity_driver_e').replace('activity_control_d','activity_control_e').replace('5.7D','5.7E').replace('SOC57D','SOC57E').replace('("zero12","zero20","p1640","p2040")','("multi12",)')
    if base=='activity_control':
        s=s.replace('matched=quiet=dense=0','matched=quiet=dense=active_mask=0').replace('dense|=bit','dense|=bit\n        elif r or h:active_mask|=bit')
        s=s[:s.index("    elif mode=='p1640'")]+"    elif dense: width=20\n"+s[s.index('    elif matched and'):]
        s=s.replace('    else: width=4','    elif active_mask.bit_count()>=2: width=12\n    else: width=4').replace('dense=dense,recent','dense=dense,active_mask=active_mask,recent')
    new.open('x').write(s)
    f.writelines(difflib.unified_diff(old.read_text().splitlines(True),s.splitlines(True),old.name,new.name))
