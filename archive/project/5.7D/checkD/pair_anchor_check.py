#!/usr/bin/env python3
"""Lightweight, independent U/firmware/source anchor check; no project imports."""
import argparse,csv,datetime,hashlib,json
from pathlib import Path
R=Path(__file__).resolve().parent;D=R.parent;P=D.parent
C=P/'5.7C';B=P/'5.7B'
ROOTS=(B.resolve(),C.resolve(),D.resolve())
def checkpath(p):
 p=Path(p).resolve()
 if not any(p.is_relative_to(x) for x in ROOTS):raise ValueError('outside read scope '+str(p))
 return p
def sha(p):
 h=hashlib.sha256()
 with checkpath(p).open('rb') as f:
  while b:=f.read(1<<20):h.update(b)
 return h.hexdigest()
def js(p):return json.loads(checkpath(p).read_text())
def rows(p):
 with checkpath(p).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write(p,r,fields=None):
 if not checkpath(p).is_relative_to(R):raise ValueError('output scope')
 with p.open('w',encoding='utf8',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields or list(r[0]),lineterminator='\n');w.writeheader();w.writerows(r)
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--out',required=True);a=ap.parse_args();o=R/a.out
 checkpath(o)
 if not o.is_relative_to(R):raise ValueError('output scope')
 o.mkdir(exist_ok=False);pairs=[];fw=[];frozen=[];deps=[]
 for batch in [C,B]:
  ss=[x for x in rows(batch/'tables/summary.csv') if x.get('kind')=='main' and x['role'] in ('U','F40','P40','P12','Boost','Joint') and (batch==C or x['program']=='HEAVY')]
  for s in ss:
   run=batch/s['run'];base=batch/s['base_run'];j=js(run/'run.json');u=js(base/'run.json')
   checks={
    'same_mapping':js(run/'mapping.json')==js(base/'mapping.json'),
    'same_programs':j['binaries']==u['binaries'],
    'same_workbegin_ticks':j['workbegin_ticks']==u['workbegin_ticks'],
    'same_roi':(j['roi_start'],j['roi_end'])==(u['roi_start'],u['roi_end']),
    'same_phase':(j['dynamic_phase_us'],j['blind_first_cpu3_us'])==(u['dynamic_phase_us'],u['blind_first_cpu3_us']),
   }
   pairs.append(dict(batch=batch.name,case=s['case'],input=s['input'],base_case=s['base_case'],run=s['run'],base_run=s['base_run'],**{k:int(v) for k,v in checks.items()},match=int(all(checks.values()))))
   for i,bin in enumerate(j['binaries']):
    p=Path(bin);in_scope=any(p.is_relative_to(x) for x in ROOTS)
    fw.append(dict(batch=batch.name,case=s['case'],cpu=i,binary=bin,in_scope=int(in_scope),bytes=p.stat().st_size if in_scope else '',sha256=sha(p) if in_scope else '',basis='physical ELF' if in_scope else 'same literal path as paired U; external source not read by this subtask'))
  if (batch/'tables/frozen_code.csv').exists():
   for z in rows(batch/'tables/frozen_code.csv'):
    h=sha(batch/z['file']);frozen.append(dict(batch=batch.name,file=z['file'],original=z['original'],current=z['current'],physical_sha256=h,match=int(h==z['original']==z['current'])))
 # Compare the complete declared external dependency sets, without dereferencing
 # paths outside the authorized project batches.
 def external(batch):
  dd={}
  for line in (batch/'external.sha256').read_text().splitlines():
   if not line.strip():continue
   h,p=line.split(None,1);dd[p.strip()]=h
  return dd
 ce=external(C);de=external(D)
 for p in sorted(set(ce)|set(de)):
  deps.append(dict(path=p,C_declared=ce.get(p,''),D_declared=de.get(p,''),same=int(ce.get(p)==de.get(p)),physical_rehash=0))
 write(o/'pair_anchors.csv',pairs);write(o/'firmware_locations.csv',fw);write(o/'frozen_code.csv',frozen);write(o/'external_declarations.csv',deps)
 ans=dict(started=datetime.datetime.now().astimezone().isoformat(),pairs=len(pairs),pair_errors=sum(not x['match'] for x in pairs),frozen_code=len(frozen),frozen_code_errors=sum(not x['match'] for x in frozen),external_declarations=len(deps),external_declaration_differences=sum(not x['same'] for x in deps),script_sha256=sha(__file__))
 (o/'summary.json').write_text(json.dumps(ans,indent=2)+'\n');print(json.dumps(ans))
if __name__=='__main__':main()
