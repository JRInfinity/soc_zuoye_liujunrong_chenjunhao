"""Deterministic, entirely synthetic smoke tests; never read project observations."""
import csv
from fractions import Fraction
import gzip
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent

def fixture(f):
    w = csv.writer(f)
    w.writerow('case program layout role slice P S M0 S0 M1 S1 M2 S2 M3 S3 mask cpu0_state cpu1_state cpu3_state gate reads0 targets0 tiles0 tiles1'.split())
    for program in ('CHASE','LIGHT','HEAVY','STREAM','PHASE'):
        for layout in ('H0','H1'):
            for role in ('U','F40','P40'):
                name=f'{program}-{layout}-{role}'
                for k in range(1,401):
                    low=(k%7 in (0,1,3)) and program!='LIGHT'
                    s0 = ['1.06','1.12','1.20','1.25','NA','1.1'][k%6] if program!='HEAVY' else 'NA'
                    s = max((x for x in (s0, '1.05') if x != 'NA'),key=float)
                    v = '0.85' if name=='PHASE-H1-F40' else ['0.85', '0.86', '0.90', '0.95', '0.97', 'NA'][k%6]
                    w.writerow([name,program,layout,role,k,v,s,('NA' if k%11==0 else k%60),s0,6,'1.05',10,'NA',50,'NA',
                                '1' if low else '0', 'steady', 'stream' if k%12 else 'mixed','compute',0,100,8 if s0=='NA' else 32,30,35])

def run():
    with TemporaryDirectory(prefix='synthetic-', dir=HERE) as d:
        root=Path(d)
        source=root/'synthetic.csv.gz'
        with gzip.open(source,'wt',newline='') as f:
            fixture(f)
        out=root/'test-results'
        subprocess.run([sys.executable, '-B', str(HERE/'diagnostics.py'), '--input',str(source),'--out',str(out)],check=True)
        with (out/'receipt.csv').open(newline='') as f:
            for item in csv.DictReader(f):
                if item['kind'] in ('chart','table'):
                    assert sha256((out/item['file']).read_bytes()).hexdigest()==item['sha256']
        with (out/'case_risk.csv').open(newline='') as f:
            by_name = {r['case']:r for r in csv.DictReader(f)}
        assert len(by_name)==10
        assert by_name['PHASE-H1-F40']['high_p']=='0'
        assert by_name['LIGHT-H0-F40']['auc_M0_new']=='NA'
        assert by_name['HEAVY-H1-F40']['S0_valid_new']=='0'
        pairs=[(k%60, int((k+1)%7 in (0,1,3))) for k in range(5,400) if k%6 in (1,2,3,4)
               and k%7 not in (0,1,3) and k%11]
        # Independent O(n^2) ranking on raw synthetic indices, including ties.
        v = [2*(x>y)+(x==y) for x,a in pairs for y,b in pairs if a and not b]
        assert float(Fraction(sum(v),2*len(v)))==float(by_name['CHASE-H0-F40']['auc_M0_new'])
    print('Synthetic CSV/visualization and exact pairwise verification passed. No observed experiment was used.')

if __name__=='__main__':
    run()
