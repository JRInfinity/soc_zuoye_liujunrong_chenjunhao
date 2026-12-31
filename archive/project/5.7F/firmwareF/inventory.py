#!/usr/bin/env python3
"""Freeze or read-only verify firmwareF. No gem5 execution."""
import argparse,csv,hashlib,json,struct
from datetime import datetime,timezone
from pathlib import Path
HERE=Path(__file__).resolve().parent
def sha(x):return hashlib.sha256(x).hexdigest()
def tab(path,rows):
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n');w.writeheader();w.writerows(rows)
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--verify',action='store_true');args=ap.parse_args()
    if args.verify:
        rows=list(csv.DictReader((HERE/'files.csv').open(encoding='utf-8')))
        bad=[]
        for r in rows:
            p=HERE/r['path'];b=p.read_bytes() if p.is_file() else b''
            if not p.is_file() or len(b)!=int(r['bytes']) or sha(b)!=r['sha256']:bad.append(r['path'])
        result=dict(status='PASS' if not bad else 'FAIL',checked=len(rows),differences=bad,files_sha256=sha((HERE/'files.csv').read_bytes()))
        print(json.dumps(result,indent=2));assert not bad;return
    assert not (HERE/'files.csv').exists(),'Freeze is write-once; use --verify afterward'
    manifest=json.loads((HERE/'manifest.json').read_text());base=(HERE.parent/'firmwareC'/'I48').read_bytes();out=[]
    for r in manifest:
        data=(HERE/r['name']).read_bytes();changed=[]
        for off in range(0xe8,0x1dc,4):
            if data[off:off+4]!=base[off:off+4]:changed.append(hex(0x10000+off))
        assert changed==['0x10130'],changed
        out.append(dict(name=r['name'],common_prefix_bytes=244,changed_words=1,changed_pcs='|'.join(changed),change='seed immediate only',baseline='firmwareC/I48',baseline_sha256=sha(base),prefix_sha256=sha(data[0xe8:0x1dc])))
    tab(HERE/'initialization_checks.csv',out)
    freeze=dict(task='SOC57F',frozen=datetime.now(timezone.utc).isoformat(),status='PASS',elfs=len(manifest),gem5_started_by_this_subtask=0,check=json.loads((HERE/'check_elf.json').read_text()),programs=[dict(name=r['name'],sha256=r['sha256'],source_sha256=r['source_sha256']) for r in manifest])
    (HERE/'FREEZE.json').write_text(json.dumps(freeze,indent=2)+'\n',encoding='utf-8')
    rows=[]
    for p in sorted(HERE.rglob('*')):
        if p.is_file() and '__pycache__' not in p.parts and p.name!='files.csv':
            b=p.read_bytes();rows.append(dict(path=p.relative_to(HERE).as_posix(),bytes=len(b),sha256=sha(b)))
    tab(HERE/'files.csv',rows)
    print(json.dumps(dict(status='FROZEN',files=len(rows),files_sha256=sha((HERE/'files.csv').read_bytes()),elfs=len(manifest)),indent=2))
if __name__=='__main__':main()
