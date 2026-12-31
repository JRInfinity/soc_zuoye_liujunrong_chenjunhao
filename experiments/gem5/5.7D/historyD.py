"""Explicitly copy selected small historical anchors and reference integers. Never import old analysis."""
import json,csv,gzip,shutil,hashlib
from analysis_plan import CROOT,PRIOR,BATCH
from pathlib import Path
from dispatchD import writer,sha
R=Path('baseline')
def table(p):
    with p.open(newline='') as f:return {x['case']:x for x in csv.DictReader(f)}
def collect():
    src=table(Path('references.csv'));out=[];refs=[]; seen=set()
    for origin,tag in [(CROOT,'C'),(PRIOR,'B')]:
        S=table(origin/'tables/summary.csv')
        L=table(origin/'tables/low_masks.csv')
        sel=[c for c in src if src[c]['origin']==origin.name]
        assert len(sel)==(192 if tag=='C' else 12)
        for c in sel:
            rec=src[c]
            d=Path(rec['path']);t=R/'proof'/c;t.mkdir(parents=True,exist_ok=True)
            assert sha(d/'receipt.json')==rec['receipt'] and sha(d/'command.txt')==rec['command']
            row=S[c]
            assert c==row['input']+'-'+row['role'] and row['base_case']==row['input']+'-U'
            m=json.load(open(d/'receipt.json'))
            assert m['exit']==0 and m['case']==c
            for file in ['receipt.json','mapping.json','command.txt','run.json','config.ini','probe_schema.json','cpu0_phase.tsv','release_witness.jsonl']:
                if (d/file).is_file():
                    shutil.copyfile(d/file,t/file)
                    assert sha(t/file)==sha(d/file)
            ref=origin/'analysis'/c/d.name/'audit.json'
            shutil.copyfile(ref,t/'audit.json')
            assert (d/'mapping.json').read_bytes()==(origin/S[row['base_case']]['run']/'mapping.json').read_bytes()
            row.update(kind='reference',run=rec['path'],base_run=src[row['base_case']]['path'],width16='0',width20='0',origin=tag)
            if tag=='B':
                row.update(group='heavy',seed='e',cpu2_program='pointer-O',useful2='NA',unit2='NA')
            out.append(row); refs.append(L[c])
        z=origin/('tables/windows.csv.gz' if tag=='C' else 'windows.csv.gz')
        if tag=='C':
            shutil.copyfile(z,R/'C.csv.gz')
            assert sha(z)==sha(R/'C.csv.gz')
        else:
            with gzip.open(z,'rt') as f,gzip.open(R/'B.csv.gz','wt',newline='') as g:
                rd=csv.DictReader(f);w=csv.DictWriter(g,fieldnames=rd.fieldnames,lineterminator='\n')
                w.writeheader();n=0
                for row in rd:
                    if row['case'] in sel:
                        w.writerow(row);seen.add(row['case']);n+=1
                assert len(seen)==12 and n==4800
        print(tag,len(sel),flush=True)
    assert len(out)==204 and all(set(z)==set(out[0]) for z in out)
    writer('baseline/reference_summary.csv',out)
    writer('baseline/reference_masks.csv',refs)
    with open(R/'proof.sha256','x') as f:
        for p in sorted(R.rglob('*')):
            if p.is_file() and p.name!='proof.sha256':print(sha(p),p,sep='  ',file=f)
if __name__=='__main__':collect()
