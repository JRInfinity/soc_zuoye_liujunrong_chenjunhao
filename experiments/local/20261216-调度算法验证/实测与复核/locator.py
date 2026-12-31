"""Resolve mixed cases and reused references to one accepted receipt in the original PC tree."""
from checks import *
import posixpath as pp

def normalize(batch_id,location,folders):
    if not location:return ''
    value=location.replace('\\','/').strip()
    if '/FinalProject/' in value:value=value.split('/FinalProject/',1)[1]
    if value.split('/')[0] not in folders.values():
        value=pp.join(folders[batch_id],value)
    value=pp.normpath(value)
    require(value.split('/')[0] in folders.values(),batch_id,location,'cannot resolve inside an indexed batch')
    return value.rstrip('/')

def index(launches):
    folders={z['stage']:z['folder'] for z in load(HERE/'inputs/batches.csv')}
    by_id={}
    by_path={}
    for z in launches:
        if not z['used']:continue
        k=z['batch'],z['case']
        p=normalize(k[0],z['run'],folders)
        require(k not in by_id and p not in by_path,k,p)
        by_id[k]=p
        by_path[p]=z
    aliases={}
    docs={}
    for d in folders:
        file='summary_compact' if d=='43A' else 'summary'
        docs[d]=load(f'{d}/{file}.csv')
        for z in docs[d]:
            key=d,z['case']
            ref=by_id.get(key)
            path=normalize(d,z.get('run'),folders)
            if not path:path=ref
            if not path and d=='44A':path=by_id.get(('43B',key[1]))
            require(path in by_path,d,key,'no receipt',path)
            if ref:require(ref==path,key,ref,path)
            require(key not in aliases)
            aliases[key]=path
    rows=[]
    for d,t in docs.items():
        for z in t:
            k=z['case'];key=d,k
            p=aliases[key];owner=by_path[p];ref=z.get('base_case','')
            fallback=aliases.get((d,ref))
            given=normalize(d,z.get('base_run'),folders)
            if given and fallback:require(fallback==given,d,k,fallback,given)
            base=given or fallback
            if ref or base:require(base in by_path,d,k,base,ref)
            denominator=by_path[base] if base else {}
            rows.append(dict(stage=d,case=k,mode=z.get('mode') or z.get('arm') or z.get('kind',''),
                         reused=int(key not in by_id),actual_stage=owner['batch'],actual_case=owner['case'],
                         actual_attempt=owner['attempt'],actual_folder=p,stats_sha256=owner['stats_sha256'],
                         command_sha256=owner['command_sha256'],reference=ref,
                         base_stage=denominator.get('batch',''),base_case=denominator.get('case',''),
                         base_folder=base or '',base_stats_sha256=denominator.get('stats_sha256','')))
    emit('各例原件与分母位置.csv',rows)
    print('Located case roles',len(rows),'incl reused or alias',sum(z['reused'] for z in rows),'paired references',sum(bool(z['base_stage']) for z in rows))
    return rows
