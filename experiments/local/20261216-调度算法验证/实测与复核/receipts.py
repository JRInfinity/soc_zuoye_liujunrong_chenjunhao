"""Match every compact table against the desktop's canonical CSV digest, independently of line endings."""
from checks import *
import re
def desktop_digests(fingerprint):
    entries={}
    for r in load(fingerprint):
        filename=next((value for value in r.values() if value.endswith('.csv')),'')
        if not filename:
            filename=next((r.get(k) for k in ('file','table','name','filename') if r.get(k)),None)
            require(filename,'file name missing',r)
            filename+='.csv'
        name=filename.replace('\\','/').split('/')[-1]
        n=next((int(r[k]) for k in ('rows','nrows','count','data_rows','n') if k in r),None)
        cols=next((int(r[k]) for k in ('cols','columns','ncols','fields','ncol') if k in r),None)
        dig=next((v.lower() for v in r.values() if re.fullmatch('[0-9A-Fa-f]{64}',v)),None)
        require(n is not None and cols and dig and name not in entries,'invalid fingerprint',r)
        entries[name]=(n,cols,dig)
    return entries

def stage(d,fp='csv_fingerprints.csv',aliases=None):
    path=IN/d
    refs=desktop_digests(path/fp)
    receipt=[]
    for p in sorted(path.glob('*.csv')):
        if p.name==fp:continue
        original=(aliases or {}).get(p.name,p.name)
        n,c,h=canonical(p)
        wanted=refs[original]
        require((n,c,h)==wanted,'check data retrieval',d,p.name,(n,c,h),wanted)
        receipt.append(dict(stage=d,file=p.name,origin=original,rows=n,columns=c,sha256=h))
    require(receipt,d)
    print(d,'matched canonical CSV',len(receipt),'tables',sum(r['rows'] for r in receipt),'rows')
    return receipt

def table_digests(inventory):
    """Independent per-stage aggregate of the PC's table-level declarations."""
    proofs=[]
    for batch,items in sorted(group(inventory,'stage').items()):
        if batch=='seal':continue
        index=indexed(items,'filename')
        records=[]
        for filename,z in sorted(index.items()):
            fields=[batch,filename,str(z['rows']),str(z['columns']),z['sha256'].lower()]
            require(all(not any(c in x for c in '\t\r\n') for x in fields))
            records.append('\t'.join(fields)+'\n')
        proofs.append(dict(stage=batch,tables=len(items),rows=sum(x['rows'] for x in items),
            local_verified=sum(x['local_verified'] for x in items),
            table_sha256=sha(''.join(records).encode('utf-8'))))
    path=IN/'seal/table_proof.csv'
    if path.exists():
        remote=indexed(load(path),'stage')
        require(remote.keys()==indexed(proofs,'stage').keys())
        for z in proofs:
            p=remote[z['stage']]
            for f in ('tables','rows','table_sha256'):
                require(str(z[f])==p[f],z['stage'],f,z[f],p[f])
            require(int(p['checked'])==z['tables'] and int(p['missing'])==int(p['mismatches'])==0,z['stage'])
            z['pc_reread_tables']=int(p['checked'])
        print('All batch table signatures matched after re-reading original PC tables:',sum(z['tables'] for z in proofs))
    emit('批次表格指纹汇总.csv',proofs)
    return proofs

def verify(stages):
    rows=[];inventory=[]
    for cfg in stages:
        tested=stage(*cfg)
        rows.extend(tested)
        d=cfg[0]
        fp=cfg[1] if len(cfg)>1 else 'csv_fingerprints.csv'
        refs=desktop_digests(IN/d/fp)
        here=indexed(tested,'origin')
        for name,(n,c,h) in sorted(refs.items()):
            if re.search(r'[-_]part[-_]?\d+\.csv$',name,re.I):continue
            inventory.append(dict(stage=d,filename=name,rows=n,columns=c,sha256=h,
                         local_verified=int(name in here),local_path=f"data/{d}/"+here[name]['file'] if name in here else '',
                         listed_in=f"data/{d}/"+fp))
    indexed(inventory,'stage','filename')
    table_digests(inventory)
    emit('台式机表清单与本机保存位置.csv',inventory)
    emit('PC与本机CSV逐表核对.csv',rows)
    return rows
