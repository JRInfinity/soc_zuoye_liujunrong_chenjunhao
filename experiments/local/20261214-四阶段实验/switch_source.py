"""Apply the isolated switch experiment's exact LF-normalized patch in memory.

No simulator, imported helper, C++ file or local build tool is executed by this
step. Only a verified 4C source and an explicit list of affected files are used.
"""
import ast
import difflib
import sys
import re
from pathlib import PurePosixPath
from auditlib import ROOT,read,sha,write,keyed
from model_source import NEW as PRIOR,apply_edits

FINAL=ROOT/'inputs'/'分窗时序模型'
DIFF=ROOT/'inputs'/'gem5_switch.diff'
FULL=ROOT/'inputs'/'system_stage4c_full.py'


def full_config():
    base=(PRIOR/'system_phase4c.py').read_bytes()
    k=b'            if args.phase4c_dma_trace and not args.row_output:\n'
    assert base.count(k)==2
    saved=base.replace(k,b'            if not args.row_output:\n')
    record,=[v for v in read('gran_dependencies.csv') if v['path'].endswith('/'+FULL.name)]
    assert len(saved)==int(record['bytes']) and sha(saved)==record['sha256']
    ast.parse(saved.decode('utf-8'),filename=FULL.name)
    return saved


def cleanpath(name):
    name=name.replace('\\','/').strip()
    parts=PurePosixPath(name).parts
    assert '..' not in parts and parts and not name.startswith('/')
    leaf=parts[-1]
    if 'npu' in parts:
        assert parts[-2]=='npu' and leaf in {p.name for p in (PRIOR/'npu').iterdir() if p.is_file()}
        return 'npu/'+leaf
    assert leaf.endswith('.py') and leaf.startswith('system_')
    return leaf


def check(create=False):
    previous=keyed('s4c_source_rebuild.csv',('rebuilt',))
    evidence=read('switch_diff_files.csv')
    meta,=read('switch_diff_summary.csv')
    patch=DIFF.read_bytes()
    assert b'\r' not in patch and patch.endswith(b'\n')
    assert sha(patch)==meta['lf_sha256'] and len(patch)==int(meta['lf_bytes'])
    parts=read('switch_diff_parts.csv')
    assert len(parts)==int(meta['parts'])
    offset=0
    for num,r in enumerate(parts,1):
        assert int(r['part'])==num
        size=int(r['lf_bytes'])
        buf=patch[offset:offset+size]
        assert sha(buf)==r['sha256'] and len(buf.splitlines())==int(r['lines'])
        assert len(buf.decode('utf-8'))==int(r['characters'])
        offset+=size
    assert offset==len(patch)
    lines=patch.decode('utf-8').splitlines(keepends=True)
    heads=[i for i,h in enumerate(lines[:-1]) if h.startswith('--- ') and lines[i+1].startswith('+++ ')]+[len(lines)]
    assert heads[0]==0
    changed={}
    for i,j in zip(heads,heads[1:]):
        left,right=(cleanpath(h[4:].split('\t')[0]) for h in lines[i:i+2])
        assert left in previous and left not in changed
        changes=[re.sub(r'^(@@ -[0-9,]+ \+[0-9,]+ @@).*$',r'\1',h) if h.startswith('@@ ') else h for h in lines[i+2:j]]
        changed[left]=right,changes
    assert len(changed)==sum(row['old_lf_sha256']!=row['new_lf_sha256'] for row in evidence)
    table={cleanpath(x['old_path']):x for x in evidence}
    assert len(table)==len(evidence) and set(changed)<=set(table)<=set(previous)
    dest={}
    proof=[]
    for name,src in sorted(previous.items()):
        raw=(PRIOR/name).read_bytes()
        assert sha(raw)==src['new_lf_sha256'] and len(raw)==int(src['new_bytes'])
        new,payload=name,raw
        if name in changed:
            new,changes=changed[name]
            payload=apply_edits(raw.decode('utf-8'),changes).encode('utf-8')
            assert payload!=raw
        if name in table:
            ref=table[name]
            assert cleanpath(ref['new_path'])==new
            assert int(ref['old_lf_bytes'])==len(raw) and int(ref['new_lf_bytes'])==len(payload)
            assert ref['old_lf_sha256']==sha(raw) and ref['new_lf_sha256']==sha(payload)
        assert new not in dest and (FINAL/new).resolve().is_relative_to(FINAL)
        dest[new]=payload
        if new.endswith(('.py','SConscript')):ast.parse(payload.decode('utf-8'),new)
        proof.append(dict(old_path=name,new_path=new,old_bytes=len(raw),new_bytes=len(payload),
                          changed=int(name in changed),pc_digest=int(name in table),
                          old_lf_sha256=sha(raw),new_lf_sha256=sha(payload)))
    assert len(dest)==10 and 'npu/tile_npu.cc' in changed
    full=full_config()
    revised=dest['system_stage4e.py']
    diff=''.join(difflib.unified_diff(full.decode().splitlines(True),revised.decode().splitlines(True),
                                    fromfile='a/'+FULL.name,tofile='b/system_stage4e.py')).encode()
    assert sha(diff)==meta['full_config_diff_sha256']
    if create:
        assert not FINAL.exists()
        if not FULL.exists():
            with FULL.open('xb') as f:f.write(full)
        FINAL.mkdir()
        for name,payload in dest.items():
            p=FINAL/name
            p.parent.mkdir(parents=True,exist_ok=True)
            with p.open('xb') as f:f.write(payload)
    assert FULL.read_bytes()==full
    assert {p.relative_to(FINAL).as_posix() for p in FINAL.rglob('*') if p.is_file()}==set(dest)
    assert all((FINAL/name).read_bytes()==b for name,b in dest.items())
    write('switch_source_rebuild.csv',proof)
    print("4E sources reconstructed from 4C:",len(changed),"files changed,",len(dest),"checked.")
    return proof


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Use without -O')
    if sys.argv[1:]==['--build-copy']:check(create=True)
    elif not sys.argv[1:]:check()
    else:raise SystemExit('Use python -B switch_source.py')
