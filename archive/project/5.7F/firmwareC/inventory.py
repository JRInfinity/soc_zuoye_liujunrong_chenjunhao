#!/usr/bin/env python3
"""Create this new firmware delivery's inventory once, or verify it read-only."""
import csv,hashlib,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    p=HERE/'files.csv'
    if '--create' in sys.argv:
        assert not p.exists(),'inventory already exists; never silently refresh expected hashes'
        paths=sorted(x for x in HERE.rglob('*') if x.is_file() and x.name!='files.csv')
        with p.open('w',encoding='utf-8',newline='') as f:
            w=csv.writer(f,lineterminator='\n');w.writerow(['path','bytes','sha256'])
            for x in paths:w.writerow([x.relative_to(HERE).as_posix(),x.stat().st_size,digest(x)])
    rows=list(csv.DictReader(p.open(encoding='utf-8',newline='')))
    for r in rows:
        x=HERE/r['path'];assert x.resolve().is_relative_to(HERE.resolve()) and not x.is_symlink()
        assert x.stat().st_size==int(r['bytes']) and digest(x)==r['sha256'],r['path']
    print('PASS firmware inventory',len(rows),'files',sum(int(r['bytes']) for r in rows),'bytes')
if __name__=='__main__':main()
