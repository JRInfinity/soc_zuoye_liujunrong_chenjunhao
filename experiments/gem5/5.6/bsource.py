"""B bitmaps use only on/off and timestamp. U/IPC/performance never enter shift generation."""
from plan import *
from archive_io import digest
import gzip
def readbits(p):
    x=[json.loads(row) for row in (p/'bank_decisions.jsonl').open()]
    assert [r['j'] for r in x]==list(range(6,401))
    assert all(r['t']==(r['j']-1)*100 for r in x)
    return '0'*5+''.join(str(r['on']) for r in x)
def verify():
    receipts={(s['case'],Path(s['path']).name):s for s in csv.DictReader((PREV/'all_raw.csv').open())}
    rows=[]
    for l in dict.fromkeys(c.layout for c in mains() if c.group=='B'):
        for role in ['U','P40']:
            p=PREV/'runs'/(l+'-'+role)/'attempt-01'
            r=json.loads((p/'receipt.json').read_text())
            assert r['archive']=='verified' and r['exit']==0
            for m in r['raw']:
                f=p/m['file']
                assert digest(f,gzip.open if m['codec']=='gzip' else open)==(m['raw_bytes'],m['raw_sha256']),f
            for f in p.iterdir():
                if f.is_file():
                    q=receipts[l+'-'+role,f.name]
                    assert digest(f)==(int(q['bytes']),q['sha256']),f
            cmd=r['argv']
            expected=arguments(Case('X',l,role,l,4),Path(r['cwd']))
            expected[2]=str(PREV/'system_direction.py')
            assert expected==cmd
            if role=='P40':
                assert (p/'mapping.json').read_bytes()==(PREV/'runs'/(l+'-U')/'attempt-01/mapping.json').read_bytes()
            bits=readbits(p)
            with gzip.open(p/'probe.jsonl.gz','rt') as fp:
                probe=[json.loads(line) for line in fp]
            for i,pt in enumerate(probe[:-1]):
                assert pt['tick']==30000000000+i*100000000 and pt['after']==[int(bits[i])*(1<<(i%2)),0]
            rows.append([l,role,len(r['raw']),len(list(p.iterdir())),bits.count('1'),hashlib.sha256(bits.encode()).hexdigest(),str(p)])
            if role=='U':assert bits=='0'*400;continue
            for off in [100,198]:
                a=bits[5:];b='00000'+a[-off:]+a[:-off]
                assert sum(map(int,b))==sum(map(int,bits))
                assert all(b[5+(i+off)%395]==bits[5+i] for i in range(395))
                dest=BATCH/'inputs'/f'B-{l}-shift{off}.bits'
                if dest.exists():assert dest.read_text().strip()==b
                else:dest.write_text(b+'\n')
    with open('b_references.csv','w') as f:
        w=csv.writer(f,lineterminator='\n');w.writerow('layout,role,receipt_files,all_files,on,bit_sha256,path'.split(','));w.writerows(rows)
    print('verifications',len(rows))
if __name__=='__main__':verify()
