"""Audit the exact simulator patch transported from the isolated build on the desktop.

The transferred bytes and metadata can be checked here. The full source trees,
binaries and compiler transcript remain on the desktop.
"""
from pathlib import PurePosixPath
from auditlib import read,ROOT,DATA,sha,keyed,write
import re

NEW_BINARY='8821865f9603f188e1322e1d815bf7b9a1f47430f336f986fba8da8f16832816'
OLD_BINARY='87bc455378ad8fc17499ac2b6311289adeed1336b307df66c206559dd0c4a09e'


def validate():
    raw=(ROOT/'inputs'/'gem5_npu.diff').read_bytes()
    text=raw.decode('utf-8')
    assert b'\r' not in raw and raw.endswith(b'\n')
    info,=read('s4c_diff_summary.csv')
    assert info['encoding']=='UTF-8' and info['newline']=='LF' and info['file']=='soc4c_part1.diff'
    assert sha(raw)==info['sha256'] and int(info['length_bytes'])==len(raw) and int(info['length_chars'])==len(text)
    record=(ROOT/'执行记录'/'04C-构建-台式机回执.txt').read_text(encoding='utf-8')
    assert NEW_BINARY in record and 'shared_old_inodes=0' in record
    assert 'internal_symlinks=0' in record and '/gem5/build/RISCV/gem5.opt' in record
    assert 'gem5 version 25.1.0.1' in record
    build,=read('s4c_build.csv')
    assert build['version']=='25.1.0.1'
    assert (build['old_gem5_sha256'],build['new_gem5_sha256'])==(OLD_BINARY,NEW_BINARY)
    assert build['diff_lf_sha256']==info['sha256'] and int(build['diff_bytes'])==len(raw)
    assert build['new_gem5_wsl'] in record and int(build['old_hash_check'])==1
    assert int(build['preserved_attempts'])==64 and int(build['accepted_cases'])==36
    files=keyed('s4c_diff_files.csv',('old_path','new_path'))
    assert len(files)==int(info['changed_files'])==6
    names={('npu/'+n,'npu/'+n) for n in ('TileNpu.py','tile_npu.cc','tile_npu.hh','dma_budget.cc','dma_budget.hh')}
    names.add(('system_confirm.py','system_phase4c.py'))
    assert names==set(files)
    cfg=files['system_confirm.py','system_phase4c.py']
    assert build['new_config']=='system_phase4c.'+cfg['new_sha256'][:16]+'.py'
    if (DATA/'s4c_diff_parts.csv').exists():
        pos=0
        pieces=read('s4c_diff_parts.csv')
        assert int(info['printed_parts'])==len(pieces)
        for j,q in enumerate(pieces,1):
            assert int(q['part'])==j
            part=raw[pos:pos+int(q['body_bytes'])]
            assert sha(part)==q['body_sha256'] and len(part.decode('utf-8'))==int(q['body_chars'])
            pos+=len(part)
        assert pos==len(raw)
    body=text.splitlines(keepends=True)
    i=0
    found=set()
    summary=[]
    while i<len(body):
        assert body[i].startswith('--- a/') and body[i+1].startswith('+++ b/')
        key=tuple(x.rstrip()[6:] for x in body[i:i+2])
        assert key in files and key not in found
        found.add(key)
        attrs=files[key]
        for col in ('old_sha256','new_sha256','old_lf_sha256','new_lf_sha256'):
            assert re.fullmatch(r'[a-f0-9]{64}',attrs[col])
        assert attrs['old_lf_sha256']!=attrs['new_lf_sha256']
        i+=2
        adding=dropping=hunks=pos_a=pos_b=0
        while i<len(body) and not body[i].startswith('--- a/'):
            h=re.fullmatch(r'@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@\n',body[i])
            assert h,body[i]
            start_a,old,start_b,new=[int(x) if x is not None else 1 for x in h.groups()]
            assert start_a>=pos_a and start_b>=pos_b and start_a-pos_a==start_b-pos_b
            pos_a=start_a+old
            pos_b=start_b+new
            i+=1
            hunks+=1
            while i<len(body) and not body[i].startswith(('--- a/','@@ ')):
                mark=body[i][0]
                assert mark in ' +-'
                adding+=mark=='+'
                dropping+=mark=='-'
                old-=mark!='+'
                new-=mark!='-'
                i+=1
            assert old==new==0
        assert hunks>0 and adding+dropping>0
        summary.append(dict(old_path=key[0],new_path=key[1],hunks=hunks,removed=dropping,added=adding,net_lines=adding-dropping))
    assert found==names
    actual=keyed('s4c_config.csv')
    counts={'func-new':12,'func-old':2,'warm-old':6,'warm-new':12,'reuse':4}
    assert len(actual)==sum(counts.values())
    for prefix,count in counts.items():
        assert sum(k.startswith(prefix+'-') for k in actual)==count
    for name,row in actual.items():
        assert row['audit']=='1' and row['version']==('old' if '-old-' in name else 'new')
        assert row['max_in_flight']=='8' and row['cycles'] in ('256','47')
        assert row['granularity']==('row' if name.endswith('-row') else 'block')
        assert (row['unified']=='1')==name.endswith('-on')
        func=name.startswith('func-')
        warm=name.startswith('warm-')
        assert row['mode']==('functional' if func else 'performance')
        assert int(row['phase4c_trace'])==int(not warm and row['version']=='new')
        assert int(row['warmup_ps'])==(0 if func else 50_000_000)
        assert (int(row['cpu_count']),int(row['npu_count']))==((4,2) if warm else (1,1))
        assert int(row['ring_tiles'])==(64 if warm else 2)
        if not warm:
            assert row['slices']=='1' and row['feedback_enabled']=='0'
            assert int(row['roi_ps'])>0 and (func or int(row['roi_ps'])==100_000_000)
        else:
            assert row['budget_period']=='24' and row['cycles']=='256'
            assert row['slices']=='5' and int(row['roi_ps'])==500_000_000
            assert row['feedback_enabled']==row['confirmation']=='1'
            assert row['dma_policy']==('rt' if '-rt-' in name else 'slack')
            assert row['media_guard']==('1024ns' if '-guard1024-' in name else '')
    invalid,=read('s4c_invalid.csv')
    assert invalid==dict(case='row-output-c64',exit_code='2',expected_rejection='1',simulator_instantiated='0')
    write('s4c_diff_audit.csv',summary)
    print('Isolated build diff:',len(raw),'bytes across',len(found),'files. SHA-256',info['sha256'])
    return summary


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Run without -O')
    validate()
