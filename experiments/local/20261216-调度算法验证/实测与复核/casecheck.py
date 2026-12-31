"""Link one measured role to its actual launch and CPU-only reference; optionally verify originals."""
from checks import *
import argparse
import gzip
import json
import tempfile
from pathlib import PurePosixPath

def records():
    launches=load(OUT/'启动记录索引.csv')
    runs=indexed([x for x in launches if x['used']=='1'],'pc_relative')
    roles=indexed(load(OUT/'各例原件与分母位置.csv'),'stage','case')
    return runs,roles

def locate(runs,roles,stage,case):
    if (stage,case) not in roles:
        raise ValueError('没有这个阶段和编号。请在复算/各例原件与分母位置.csv 中查 stage 和 case 两列。')
    rule=roles[stage,case]
    run=runs[rule['actual_folder']]
    for field in ('stats_sha256','command_sha256'):
        require(run[field]==rule[field],case,field)
    for k,f in [('batch','actual_stage'),('case','actual_case'),('attempt','actual_attempt')]:
        require(run[k]==rule[f],case,k)
    require(int(rule['reused'])==int((run['batch'],run['case'])!=(stage,case)))
    out=[('本例',run)]
    if rule['base_folder']:
        baseline=runs[rule['base_folder']]
        require((baseline['batch'],baseline['case'])==(rule['base_stage'],rule['base_case']))
        require(rule['base_stats_sha256']==baseline['stats_sha256'])
        if baseline!=run:out.append(('四核分母',baseline))
    return out

def read_and_verify(stream,signature,size=None):
    h=hashlib.sha256();seen=0
    while chunk:=stream.read(2**20):
        seen+=len(chunk)
        if size is not None:require(seen<=size,'more uncompressed bytes than expected')
        h.update(chunk)
    require(size is None or size==seen,'length',size,seen)
    require(h.hexdigest()==signature,'byte content differs',signature,h.hexdigest())
    return seen

def files(root,run):
    base=Path(root).resolve(strict=True)
    require(base.is_dir())
    path=PurePosixPath(run['pc_relative'])
    require(not path.is_absolute() and '..' not in path.parts and '\\' not in str(path) and ':' not in str(path))
    local=(base/path).resolve(strict=True)
    require(local.is_relative_to(base) and local.is_dir(),local)
    report={}
    for filename,field,size in [('command.txt','command_sha256',None),
                               ('stats.txt','stats_sha256',int(run['stats_bytes']))]:
        options=[local/(filename+s) for s in ('','.gz')]
        found=False
        for item in options:
            if not item.is_file():continue
            found=True
            require(item.resolve(strict=True).is_relative_to(base),item)
            opener=gzip.open if item.suffix=='.gz' else open
            with opener(item,'rb') as f:
                n=read_and_verify(f,run[field],size)
            report[item.name]=n
        require(found,'缺少原件',local,filename)
    return report

def test():
    runs,roles=records()
    matches=Counter()
    for d,k in roles:
        items=locate(runs,roles,d,k)
        matches[len(items)]+=1
    require(set(matches)=={1,2})
    require(locate(runs,roles,'44A','V-B-t8350')[0][1]['batch']=='43B')
    require(locate(runs,roles,'43C','D5-cpu-only')[0][1]['case']=='p5000-cpu-only')
    require(locate(runs,roles,'43D','D1-rhe')[0][1]['case']=='D1-ru20')
    plain=b'sample-counts\r\n'*95341
    with gzip.GzipFile(fileobj=io.BytesIO(gzip.compress(plain))) as z:
        require(read_and_verify(z,sha(plain),len(plain))==len(plain))
    with tempfile.TemporaryDirectory(prefix="soc-casecheck-") as base:
        demo=Path(base)/'batch'/'run';demo.mkdir(parents=True)
        command=b'local test\n'
        (demo/'command.txt').write_bytes(command)
        (demo/'stats.txt.gz').write_bytes(gzip.compress(plain))
        mock=dict(pc_relative='batch/run',command_sha256=sha(command),stats_sha256=sha(plain),stats_bytes=str(len(plain)))
        require(files(base,mock)=={'command.txt':len(command),'stats.txt.gz':len(plain)})
        try:files(base,dict(mock,pc_relative='../run'))
        except ValueError:pass
        else:raise ValueError('directory boundary not enforced')
    for junk,k in ((plain+b'\x00',len(plain)),(b'?',1),(plain,len(plain)+1)):
        try:read_and_verify(io.BytesIO(junk),sha(plain),k)
        except ValueError:pass
        else:raise ValueError('failed to detect corruption')
    print('One-case locator verified',len(roles),'roles including aliases, paired launch paths and compressed byte tests.')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage',help='e.g. 41, 42M, 43C, 44B')
    parser.add_argument('case',help='e.g. p100-c2')
    parser.add_argument('--pc',type=Path,help='PC FinalProject folder that contains the named research-* directories')
    args=parser.parse_args()
    db=records()
    resolved=locate(*db,args.stage,args.case)
    print('请求的阶段和编号',args.stage,args.case)
    print('原件复用',('否','是')[int(db[1][args.stage,args.case]['reused'])])
    for label,row in resolved:
        print('\n'+label,row['batch'],row['case'],row['attempt'])
        for field in ('pc_relative','start_bjt','end_bjt','exit_code','stats_bytes','stats_sha256','command_sha256'):
            print(field,row[field],sep='\t')
        if args.pc:
            proof=files(args.pc,row)
            print('原件复核通过，字节数',json.dumps(proof,ensure_ascii=False))
    if not args.pc:print('\n仅查询收据与路径。未读取台式机大文件。')
    else:print('\n已按解压原始字节核对 command.txt 与 stats.txt。其他原件及模拟重跑另查台式机归档。')
if __name__=='__main__':main()
