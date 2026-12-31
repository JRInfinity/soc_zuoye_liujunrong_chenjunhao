"""5.3A offline study. Python 3.10+, standard library only."""
from pathlib import Path
from collections import Counter, defaultdict
import csv, hashlib, json, sys, io, gzip
from fractions import Fraction as F
R=Path(__file__).resolve().parent
S=R/'sources'
M=S/'5.2'
K=S/'4.2M'
T=R/'tables'
O=R.parent/'5.1-5.2'
A=R.parent/'4.2M'
NA='NA'
def sha(x):return hashlib.sha256(x).hexdigest()
def records(path,delimiter=','):
    with path.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f,delimiter=delimiter))
def j(path):return json.loads(path.read_text(encoding='utf-8'))
def norm(p):
    with p.open(encoding='utf-8-sig',newline='') as f:v=list(csv.reader(f))
    b=io.StringIO(newline='')
    csv.writer(b,lineterminator='\n').writerows(v)
    assert all(len(x)==len(v[0]) for x in v),p
    return len(v)-1,len(v[0]),sha(b.getvalue().encode())
def write(p,rs,keys=None):
    rs=list(rs); p.parent.mkdir(exist_ok=True,parents=True)
    if not keys:keys=list(rs[0])
    with p.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,keys,lineterminator='\n',restval='NA')
        w.writeheader();w.writerows(rs)
def rate(a,b):return a/b if b else NA
def getrows():
    return [t for t in records(M/'summary.csv') if t['kind'] in ('main','extra') and (t['mode'].startswith('fixed') or t['mode']=='cpu-only')]
def segpath(t):return M/'analysis'/t['case']/Path(t['run']).name/'segments_100us.csv'
def frozen():
    assert sha((R/'PROTOCOL.md').read_bytes())==(R/'PROTOCOL.sha256').read_text().split()[0]=='4d63a4733b0052ecdad33f998abe2c74fd0aecec7698f3f33112dd6aad705362'
