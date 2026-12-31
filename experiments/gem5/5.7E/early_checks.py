"""Read only complete receipts for the first four planned roles."""
import csv,json,gzip
from pathlib import Path
for record in list(csv.DictReader(open('cases.csv')))[:4]:
    name=record['case'];zero=record['input']+'-Zero20'
    def data(p):
        with gzip.open(p/'edges.jsonl.gz','rt') as f:
            u=[json.loads(next(f))[:3] for _ in range(131)]
        return [[a[0],a[2],b[1][9]-a[1][9],b[1][18]-a[1][18],b[1][19]-a[1][19]] for a,b in zip(u,u[1:])]
    a,b=data(Path('../5.7D/runs')/zero/'attempt-01'),data(Path('runs')/name/'attempt-01')
    print(name,'[left_us, mask, blocked, npu0, npu1]',[(x,y) for x,y in zip(a,b) if x!=y][:2])
