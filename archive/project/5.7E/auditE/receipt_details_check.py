#!/usr/bin/env python3
"""Read-only receipt/inventory/command identity supplement, no project imports."""
import argparse,datetime,hashlib,json,sys
from pathlib import Path
import evidence_check as a

def main():
    p=argparse.ArgumentParser();p.add_argument('--out',required=True);v=p.parse_args();out=a.safe(a.HERE/v.out)
    if not out.is_relative_to(a.HERE):raise ValueError('write scope')
    out.mkdir(exist_ok=False);checks=[];extra=[];started=datetime.datetime.now().astimezone().isoformat()
    cs,ds=a.historical_summaries()
    for batch,ss,fn in [(a.C,cs,'tables/raw_files.csv'),(a.D,ds,'inventory/raw_files.csv')]:
        inv={x['path']:x for x in a.rows(batch/fn)}
        for s in ss:
            run=(batch/s['run']).resolve();r=a.js(run/'receipt.json');errs=[]
            for q in r['raw']:
                path=str((run/q['file']).relative_to(batch));z=inv.get(path)
                if z is None:errs.append('receipt raw absent inventory '+q['file']);continue
                expected=(str(q['raw_bytes']),q['raw_sha256']);actual=(z['raw_bytes'],z['raw_sha256'])
                if expected!=actual:errs.append('receipt/inventory raw mismatch '+q['file'])
                if str(q['archive_bytes'])!=z.get('size',z.get('stored')):errs.append('receipt/inventory stored bytes '+q['file'])
                if z.get('codec',q['codec'])!=q['codec']:errs.append('codec mismatch '+q['file'])
            for fn2 in ['command.txt','launch.json','system_used.py','receipt.json']:
                f=run/fn2;key=str(f.relative_to(batch));n,h=a.smallsha(f);z=inv.get(key)
                # Older C raw_files deliberately omitted direct files. Mark the
                # missing registered anchor; compare command with attempts in
                # the main audit and always record fresh physical fingerprints.
                ok=None if z is None else (str(n)==z.get('size',z.get('stored')) and h==z['sha256'])
                extra.append(dict(batch=batch.name,case=s['case'],attempt=run.name,file=fn2,bytes=n,sha256=h,inventory_present=int(z is not None),inventory_match='' if ok is None else int(ok)))
                if ok is False:errs.append('direct file differs inventory '+fn2)
            l=a.js(run/'launch.json')
            if l.get('argv')!=r['argv']:errs.append('launch argv differs receipt')
            checks.append(dict(batch=batch.name,case=s['case'],attempt=run.name,receipt_raw=len(r['raw']),match=int(not errs),errors='; '.join(errs)))
    a.write(out/'receipt_inventory.csv',checks);a.write(out/'direct_inventory.csv',extra)
    ans=dict(started=started,ended=datetime.datetime.now().astimezone().isoformat(),roles=len(checks),errors=sum(not x['match'] for x in checks),direct_files=len(extra),direct_not_in_raw_inventory=sum(not x['inventory_present'] for x in extra),script_sha256=a.smallsha(__file__)[1])
    (out/'summary.json').write_text(json.dumps(ans,indent=2)+'\n');print(json.dumps(ans));return int(ans['errors']>0)
if __name__=='__main__':sys.exit(main())
