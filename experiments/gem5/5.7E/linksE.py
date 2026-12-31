"""Preserve cross-review sources read-only, with explicit links."""
from pathlib import Path
import shutil,csv,hashlib
P=Path.cwd().parent
C=P/'5.7C'
D=P/'5.7D'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
targets=list((C/'reviewC').glob('*.py'))+[D/'reviewD/formal-crosscheck-01'/x for x in ('status.csv','checks.csv')]
with open('evidence/source_links.csv','x',newline='') as out:
    w=csv.writer(out,lineterminator='\n');w.writerow(('relative_to_FinalProject','copy','size','sha256'))
    for p in sorted(targets):
        q=Path('evidence')/('reviewC_sources' if p.is_relative_to(C) else 'D_crosscheck')/p.name
        q.parent.mkdir(exist_ok=True)
        assert not q.exists();shutil.copyfile(p,q);assert sha(p)==sha(q)
        w.writerow([p.relative_to(P),q,q.stat().st_size,sha(q)])
print('linked',len(targets))
