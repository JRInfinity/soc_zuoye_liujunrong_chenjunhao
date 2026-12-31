from plan import BATCH,OLD
from pathlib import Path
from archive_io import digest
from native_support import table
import difflib
out=BATCH/'changeset';out.mkdir(exist_ok=True)
files=['system_direction.py','direction_driver.py','address_layout.py','bank_control.py','probe_reference.py','schedule.py','plan.py','run.py','archive_io.py','campaign.py','audit.py','audit_native.py','gate_audit.py']
compare=[(OLD/f,BATCH/f) for f in files]
compare.extend([(BATCH/'mem_ctrl.old.cc',BATCH/'mem_ctrl.cc'),(BATCH/'inputs/pointer-SH.S',BATCH/'firmware/pointer_dual.S'),(BATCH/'engineering/pointer_dual.S',BATCH/'firmware/pointer_dual.S'),(BATCH/'issues/va-error/make_fw.py',BATCH/'make_fw.py'),(BATCH/'issues/review-before-empty-cuts/audit_55.py',BATCH/'review/audit_55.py')])
index=[]
with (out/'sources.diff').open('w',encoding='utf8') as f:
    for a,b in compare:
        n,x=digest(a);m,y=digest(b)
        u,v=[str(t.relative_to(BATCH.parent)) for t in (a,b)]
        index.append(dict(old=u,new=v,old_bytes=n,new_bytes=m,old_sha256=x,new_sha256=y,changed=int(x!=y)))
        f.writelines(difflib.unified_diff(a.read_text().splitlines(True),b.read_text().splitlines(True),u,v))
table(out/'versions.csv',index)
print('compared',len(index),'files;',sum(v['changed'] for v in index),'changed',digest(out/'sources.diff'))
