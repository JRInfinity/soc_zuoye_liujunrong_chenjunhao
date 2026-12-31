"""Build a sibling review bundle and test it in a fresh directory. No network or gem5.
Run this maintainer script from a dedicated clean project copy, never from its parent.
"""
from datetime import datetime,timezone,timedelta
import hashlib
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from zipfile import ZipFile,ZIP_DEFLATED
from verify import HERE,MANIFEST,digest,files

ALLOWED={'.py','.md','.cjs','.svg','.png','.csv','.txt','.S','.html','.template','.diff','.json','.patch'}
ONE_DAY=timezone(timedelta(hours=8))


def timestamp():
    return datetime.now(ONE_DAY).isoformat(timespec='seconds')


def digest_text(a):
    return ''.join(h+'  '+k+'\n' for k,h in sorted(a.items()))


def filehash(path):
    h=hashlib.sha256()
    with path.open('rb') as src:
        for buf in iter(lambda:src.read(2**20),b''):h.update(buf)
    return h.hexdigest()


def cleancheck():
    assert HERE.parent!=HERE and (HERE/'verify.py').is_file() and (HERE/'inputs/pc_batches.csv').is_file()
    for p in HERE.rglob('*'):
        assert p.resolve().is_relative_to(HERE) and not p.is_symlink(),p
        assert not any(q.startswith('.') for q in p.relative_to(HERE).parts),p
    for p in files(HERE):
        src=p.relative_to(HERE).parts
        is_model=(len(src)==4 and src[0]=='inputs' and src[1] in ('原始模型','行时序模型','分窗时序模型') and
                  src[2]=='npu' and (p.suffix in ('.hh','.cc') or p.name=='SConscript'))
        assert p.suffix in ALLOWED or is_model,(p.name,'review before archiving')
        assert p.stat().st_size<30*2**20,(p.name,'unexpected size')


def verify_copy(where):
    result=subprocess.run([sys.executable,"-X","utf8","-B",str(where/'verify.py')],cwd=where,
                          encoding='utf-8',errors='strict',capture_output=True,check=False)
    if result.returncode:
        print(result.stdout)
        print(result.stderr)
        raise RuntimeError(f"Failed verification ({result.returncode})")
    return result.stdout.rstrip()


def packcopy(source,target,title):
    assert source.resolve()!=target.resolve() and not target.exists()
    hashes=digest(source)
    manifest=(source/MANIFEST)
    hashes[MANIFEST]=filehash(manifest)
    assert all((source/name).is_file() for name in hashes)
    members={title+'/'+name:sha for name,sha in sorted(hashes.items())}
    with ZipFile(target,'x',compression=ZIP_DEFLATED,compresslevel=9) as archive:
        for name in members:
            p=source/name.split('/',1)[1]
            archive.write(p,name)
    return members


def check_zip(filename,members,title,check_scripts=True):
    with tempfile.TemporaryDirectory(prefix='soc-final-unzip-') as td:
        folder=Path(td).resolve()
        with ZipFile(filename) as z:
            assert z.namelist()==list(members) and z.testzip() is None
            for item in z.infolist():
                assert item.filename.startswith(title+'/') and not item.is_dir()
                out=(folder/item.filename).resolve()
                assert out.is_relative_to(folder/title) and not out.exists()
                assert not stat.S_ISLNK(item.external_attr>>16)
                z.extract(item,path=folder)
                assert filehash(out)==members[item.filename]
        if check_scripts:
            return verify_copy(folder/title)
    return 'dry run only'


def do_pack():
    cleancheck()
    stem=HERE.name+'-本机复核包'
    target=HERE.parent/(stem+'.zip')
    receipt=HERE.parent/(stem+'-解包验收.txt')
    tag=HERE.parent/(stem+'.zip.sha256')
    for p in [target,receipt,tag]:
        if p.exists():raise FileExistsError(p)
    now=timestamp()
    before=digest(HERE)
    raw=digest_text(before)
    manifest=HERE/MANIFEST
    if not manifest.exists():
        with manifest.open("x",encoding="utf-8",newline="\n") as f:f.write(raw)
    elif manifest.read_text(encoding='utf-8')!=raw:
        raise RuntimeError('An earlier checksum manifest is present. Use a separate release copy.')
    report=verify_copy(HERE)
    print(report,flush=True)
    assert digest(HERE)==before
    members=packcopy(HERE,target,HERE.name)
    second=check_zip(target,members,HERE.name)
    assert report==second
    recorded=filehash(target)
    with tag.open('x',encoding='utf-8',newline='\n') as f:f.write(recorded+'  '+target.name+'\n')
    summary=f"""本机复核包验收记录
开始 {now}
完成 {timestamp()}
文件 {target.name}
包内文件数 {len(members)}（包括内部 SHA256SUMS.txt）
包内未压缩字节 {sum((HERE/k).stat().st_size for k in list(before)+[MANIFEST])}
ZIP 字节 {target.stat().st_size}
SHA-256 {recorded}
Python {sys.version.split()[0]}
核对内容包括 CRC、全部成员路径、逐文件 SHA-256、全新目录解包及独立计算。
源目录和解包目录均运行 verify.py，两次标准输出相同。
此处复核的是项目输出、转存数据和派生分析。完整 gem5 运行文件另存于台式机。

{second}
"""
    with receipt.open('x',encoding='utf-8-sig',newline='\n') as f:f.write(summary)
    assert filehash(target)==recorded and tag.read_text(encoding='utf-8').startswith(recorded+'  ')
    print(summary,flush=True)


def selftest():
    cleancheck()
    with tempfile.TemporaryDirectory(prefix='soc-final-package-test-') as td:
        d=Path(td)
        root=d/'压缩测试'
        root.mkdir()
        for name in ['data/s3_pairs.csv','执行记录/预登记-静态对照补充.md','图表/01-同轨迹换仲裁.svg']:
            p=root/name
            p.parent.mkdir(exist_ok=True,parents=True)
            p.write_bytes((HERE/name).read_bytes())
        (root/MANIFEST).write_text(digest_text(digest(root)),encoding='utf-8',newline='\n')
        archive=d/'test.zip'
        members=packcopy(root,archive,root.name)
        assert len(members)==4
        assert check_zip(archive,members,root.name,False)=='dry run only'
        assert not (d/'test.zip.sha256').exists()
    print('Archive smoke test passed. No production archive has been made.')


if __name__=='__main__':
    if not __debug__ or sys.version_info<(3,10):
        raise RuntimeError('Run Python 3.10 or newer without -O.')
    if sys.argv[1:]==['--release']:do_pack()
    elif sys.argv[1:]==['--test']:selftest()
    else:raise SystemExit('Use --test to test. Use --release only to build a new immutable release.')
