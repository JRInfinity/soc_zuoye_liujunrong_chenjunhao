from transfer56 import save,root,csv_rows
from archive_io import digest
from pathlib import Path
def main():
    ff=root/'freeze'
    rows=csv_rows(ff/'files.csv');roster=csv_rows(ff/'roster.csv')
    assert digest(ff/'files.csv')[1]==(ff/'sealed.sha256').read_text().split()[0]
    obs=csv_rows(root/'probe_runs/seed_fingerprints.csv')
    proof=[]
    print('Frozen at',(ff/'timestamp.txt').read_text().strip())
    for g,t in [('C',100),('D',112)]:
        for seed in 'gh':
            source=[x for x in roster if x['seed']==seed and x['group']==g]
            assert len(source)==t//2
            data=[u for u in obs if u['seed']==seed]
            assert len(data)==4 and len(set(u['observed_chain_sha256'] for u in data))==1
            proof.append(dict(group=g,seed=seed,seed_hex=data[0]['seed_hex'],cases=len(source),u=sum(u['role']=='U' for u in source),phases='|'.join(sorted(set(u['first1_us']+'/'+u['first3_us'] for u in source))),frequencies='75|90',observed_chain_sha256=data[0]['observed_chain_sha256'],observed_first256_sha256=data[0]['observed_first256_sha256'],frozen_files=len(rows),frozen_sha256=digest(ff/'files.csv')[1],commands_sha256=digest(ff/'commands.csv')[1],frozen_at=(ff/'timestamp.txt').read_text().strip(),all_probes_at=(ff/'probe.pass').read_text().split()[0]))
    save('frozen',proof)
    save('timing',root/'timing_checks.csv')
    save('chains',obs,'seed probe_program chain main_sha256 node_count node_bytes unique_nodes ring_closure observed_chain_sha256 match')
if __name__=='__main__':main()
