"""Read the four-stage project patch as text. Never import the simulator sources.

Comparison uses UTF-8 bytes with LF. --build-copy writes the checked new model
to a new local inputs/行时序模型 directory once. Normal verification is read-only.
"""
from pathlib import PurePosixPath
import sys
import re
import ast
from auditlib import ROOT,read,keyed,sha,write

ORIG=ROOT/'inputs'/'原始模型'
NEW=ROOT/'inputs'/'行时序模型'
PATCH=ROOT/'inputs'/'gem5_npu.diff'


def apply_edits(text,hunks):
    base=text.splitlines(keepends=True)
    dest=[]
    prev=0
    i=0
    while i<len(hunks):
        h=re.fullmatch(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@\n',hunks[i])
        assert h,hunks[i]
        a,n,b,m=(int(k or '1') for k in h.groups())
        a-=1
        b-=1
        assert 0<=prev<=a<=len(base)
        dest.extend(base[prev:a])
        assert len(dest)==b
        i+=1
        j=a
        while i<len(hunks) and not hunks[i].startswith('@@ '):
            action,payload=hunks[i][0],hunks[i][1:]
            assert action in ' +-'
            if action in ' -':
                assert j<len(base) and base[j]==payload,(j+1,payload,base[j])
                j+=1
            if action in ' +':dest.append(payload)
            i+=1
        assert j==a+n and len(dest)==b+m
        prev=j
    dest.extend(base[prev:])
    return ''.join(dest)


def rebuild(draft=False,create=False):
    assert not draft or not create
    changed=keyed('s4c_diff_files.csv',('old_path',))
    lines=PATCH.read_text(encoding="utf-8").splitlines(keepends=True)
    begin=[idx for idx,line in enumerate(lines) if line.startswith('--- a/')]+[len(lines)]
    assert begin[0]==0 and len(begin)==7
    outputs={}
    edits={}
    for i,j in zip(begin,begin[1:]):
        name=lines[i][6:].strip()
        assert lines[i+1].startswith('+++ b/') and name not in edits and name in changed
        ref=changed[name]
        assert ref['new_path']==lines[i+1][6:].strip()
        edits[name]=lines[i+2:j]
    assert edits.keys()==changed.keys()
    local={p.relative_to(ORIG).as_posix():p for p in ORIG.rglob('*') if p.is_file()}
    assert set(changed)-set(local)<=({'system_confirm.py'} if draft else set())
    details=[]
    for name,path in sorted(local.items()):
        assert name.startswith('npu/') or name=='system_confirm.py'
        source=path.read_bytes()
        assert b'\r' not in source
        old=sha(source)
        if name in edits:
            ref=changed[name]
            assert old==ref['old_lf_sha256'] and len(source)==int(ref['old_bytes'])
            dest=ref['new_path']
            updated=apply_edits(source.decode('utf-8'),edits[name]).encode('utf-8')
            assert sha(updated)==ref['new_lf_sha256'] and len(updated)==int(ref['new_bytes'])
        else:
            dest=name
            updated=source
        assert (NEW/dest).resolve().is_relative_to(NEW) and dest not in outputs
        if dest.endswith('.py') or dest.endswith('SConscript'):
            ast.parse(source.decode('utf-8'),filename=name)
            ast.parse(updated.decode('utf-8'),filename=dest)
        outputs[dest]=updated
        details.append(dict(original=name,rebuilt=dest,patched=int(name in edits),old_bytes=len(source),
                            new_bytes=len(updated),old_lf_sha256=old,new_lf_sha256=sha(updated)))
    if not draft or len(local)==10:
        assert {'npu/dma_client.hh','npu/SConscript','npu/stream_dma.cc','npu/stream_dma.hh'}<=outputs.keys()
        inventory=read("s4c_source_inventory.csv")
        covered=set()
        for row in inventory:
            key=row['path'].replace('\\','/')
            if key.endswith('system_confirm.py'):key='system_confirm.py'
            else:key='npu/'+PurePosixPath(key).name
            assert key in local and key not in covered
            covered.add(key)
            raw=local[key].read_bytes()
            assert len(raw)==int(row['lf_bytes']) and sha(raw)==row['lf_sha256']
            assert len(raw.splitlines())==int(row["lines"])
            assert int(raw.endswith(b'\n'))==int(row['trailing_lf'])
        assert len(inventory)==len(local)==10 and covered==set(local)
    if create:
        assert not NEW.exists(),'Will not overwrite existing model directory'
        NEW.mkdir()
        for name,b in outputs.items():
            p=NEW/name
            p.parent.mkdir(parents=True,exist_ok=True)
            with p.open('xb') as f:f.write(b)
    if not draft or NEW.exists():
        assert set(outputs)=={p.relative_to(NEW).as_posix() for p in NEW.rglob('*') if p.is_file()}
        for name,data in outputs.items():assert data==(NEW/name).read_bytes()
    write('s4c_source_rebuild.csv',details)
    print("Project source reconstruction:",sum(r['patched'] for r in details),"patches applied byte-for-byte,",len(local),"project source files checked.")


if __name__=='__main__':
    if not __debug__:raise RuntimeError("Run without -O")
    if sys.argv[1:]==['--build-copy']:rebuild(create=True)
    elif sys.argv[1:]==['--draft']:rebuild(draft=True)
    elif not sys.argv[1:]:rebuild()
    else:raise SystemExit("Use: python -B model_source.py")
