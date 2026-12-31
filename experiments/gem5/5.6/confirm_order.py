from plan import *
import struct,csv
from archive_io import now,digest
def main():
    with open('probe_runs/seed_fingerprints.csv') as f: records=list(csv.DictReader(f))
    assert len(records)==8
    for seed in 'gh':
        seq=list(range(65536));s=SEEDS[seed]
        for j in reversed(range(1,len(seq))):
            s^=s<<13&0xffffffffffffffff;s^=s>>7;s^=(s<<17)&0xffffffffffffffff
            k=s%(j+1);seq[k],seq[j]=seq[j],seq[k]
        want=struct.pack('<65536I',*seq)
        for key in ['O','SH','dual']:
            root=BATCH/'probe_runs'/(seed+'-'+key)
            ds=[d for d in root.glob('attempt-*') if (d/'audit.json').exists()]
            assert len(ds)==1;dest=ds[0]
            status=json.loads((dest/'status.json').read_text())
            assert status['accepted']==1 and status['exit']==0
            r=(dest/'observed-chain.bin').read_bytes()
            assert (r[24:] if key=='dual' else r)==want*(1+(key=='dual'))
            for row in (v for v in records if v['seed']==seed and v['probe_program']==key):
                assert row['observed_chain_sha256']==hashlib.sha256(want).hexdigest()
                assert row['main_sha256']==digest(ROOT/'firmware'/(seed+'-'+key))[1]
    z=now()+' 6 RV64 exporters / 8 chains independently matched '+digest(BATCH/'probe_runs/seed_fingerprints.csv')[1]+'\n'
    print(z);(BATCH/'freeze/probe.pass').write_text(z)
if __name__=='__main__':main()
