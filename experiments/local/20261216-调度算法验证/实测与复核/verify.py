"""Read-only review of the casebook. Run python -X utf8 -B verify.py (Python 3.10+)."""
from pathlib import Path
from hashlib import sha256
import csv
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
from urllib.parse import unquote
from checks import require
ROOT=Path(__file__).resolve().parent
MANIFEST='SHA256SUMS.txt'
def digest(p):
    h=sha256()
    with p.open('rb') as f:
        for part in iter(lambda:f.read(1024*1024),b''):h.update(part)
    return h.hexdigest()

def safe_path(folder,name):
    path=folder/name
    require(str(name) and not Path(name).is_absolute() and '..' not in Path(name).parts and
            path.resolve().is_relative_to(folder.resolve()) and not path.is_symlink(),'unsafe path',name)
    return path

def manifest(folder):
    records={}
    content=(folder/MANIFEST).read_text(encoding='utf8')
    for line in content.splitlines():
        h,k=line.split('  ',1)
        require(re.fullmatch('[a-f0-9]{64}',h) and k not in records and k!=MANIFEST,k)
        p=safe_path(folder,k)
        require(p.is_file() and digest(p)==h,'missing or changed file',k)
        records[k]=h
    require(records and 'reproduce.py' in records and 'verify.py' in records)
    print('Manifest matched',len(records),'files.',flush=True)
    return records

def check_reader(folder,records):
    """Check page contents against the measured tables without running JavaScript."""
    html=(folder/'实验结果查询.html').read_text(encoding='utf8')
    raw,=re.findall(r'<script id="data" type="application/json">(.*?)</script>',html,flags=re.S)
    payload=json.loads(raw)
    cases=payload['runs']
    names=set()
    visible=0
    tables={}
    with (folder/'复算/各例原件与分母位置.csv').open(encoding='utf-8-sig',newline='') as f:
        paths={(row['stage'],row['case']):row for row in csv.DictReader(f,strict=True)}
    book=(folder/'实验报告.html').read_text(encoding='utf8')
    sections=dict(re.findall(r'<article id="([^"]+)" data-md="([^"]+)">',book))
    def csv_source(key):
        if key not in tables:
            require(key in records,key)
            with (folder/key).open(encoding='utf-8-sig',newline='') as f:
                entries=list(csv.DictReader(f,strict=True))
            db={r['case']:r for r in entries}
            require(len(db)==len(entries))
            tables[key]=db
        return tables[key]
    for k,q in cases.items():
        d='data/'+q['source']+'/'
        if 'sourceData' in q:require(q['sourceData'] in records,k,q['sourceData'])
        r=csv_source(d+'summary.csv')[k]
        anchor=paths[q['source'],k]
        require(q['folder']==anchor['actual_folder'] and q['baseFolder']==anchor['base_folder'])
        require(q['origin']==anchor['actual_stage']+' / '+anchor['actual_case'])
        mask=csv_source(d+'low_masks.csv')[k]['low_mask']
        require(len(mask)==400 and q['mask']==mask and q['base']==r['base_case'] and q['run']==r['run'],k)
        for i in range(4):
            require(q['inst'][i]==int(r[f'cpu{i}_inst']) and q['binst'][i]==int(r[f'base_cpu{i}_inst']))
        if 'gate' in q:
            require(len(q['gate'])==2 and all(len(z)==400 for z in q['gate']))
            require([sum(int(t,21)*5 for t in gate) for gate in q['gate']]==q['exposure'])
            require(sum(b-a for a,b in q['slow'])==q['slowUs'])
    for tab in payload['tabs']:
        require(sections[tab['chapter']]==tab['doc'],tab['doc'])
        require(tab['doc'] in records and tab['source'] in records,tab['id'],tab['doc'],tab['source'])
        for c in tab['choices']:
            require(c['rows'])
            for r in c['rows']:
                k=r['k']
                q=cases[k]
                src=csv_source('data/'+q['source']+'/summary.csv')[k]
                # 4.2M compares the same governor names under two counter definitions.
                key=('matched_' if q['source']=='42M' else '')+src['mode']
                require(r['mode']==key and int(src['low_slices'])==r['low'],k,key,r['mode'])
                require(r['npu']==[int(src[f'npu{i}_tiles']) for i in (0,1)])
                require(r['tile']==sum(r['npu']) and r['slot']==int(src['slots']) and r['grant']==int(src['grants']))
                require(r['lost']==[int(src[f'{m}_loss']) for m in ('isp','display')])
                require(r['passmain']==int(all(10*a>=9*b for a,b in zip(q['inst'],q['binst'])) and not any(r['lost'])))
                require(r['masksum']==[sum((int(t,16)>>i)&1 for t in q['mask']) for i in range(4)])
                names.add(k)
                visible+=1
    require(names==set(cases),'unlisted page cases',names^set(cases))
    if 'data/44C/summary.csv' in records:
        verify_device_timeline(folder,cases,csv_source('data/44C/summary.csv'),csv_source('data/44C/dose.csv'))
    print('Measured page entries',visible,'distinct case roles',len(names),'views',len(payload['tabs']),flush=True)

def verify_device_timeline(folder,cases,measured,dose):
    # Read each 5 us subinterval directly from the written schedule. Do not call directed.gated().
    counts=0
    choices={}
    for method,n in [('bank',39),('active',40)]:
        with (folder/('data/44C/'+method+'_votes.csv')).open(encoding='utf-8-sig',newline='') as f:
            votes=list(csv.DictReader(f,strict=True))
        require(len(votes)==20*n)
        for r in votes:
            key=r['case'],int(r['k'])
            require(key not in choices)
            choices[key]=r['choice']
    for name,z in dose.items():
        q=cases[name]
        m=measured[name]['mode']
        if m.startswith('fixed'):
            require('gate' not in q and 'votes' not in q)
            continue
        require(q['costOnly']==(m in ('probe','neutral')))
        require([q['n0'],q['n1'],q['blocked']]==[int(z[k]) for k in ('n0','n1','blocked')])
        votes=''.join(choices.get((name,k),'-') for k in range(40))
        require(q['votes']==(votes if m in ('active','bank') else ''))
        for i in range(400):
            epoch,place=divmod(i,10)
            exp=[0,0]
            for t in range(place*100,place*100+100,5):
                if m in ('active','probe','neutral') and t<240:
                    if 60<=t<120:exp[epoch%2]+=1
                    if 180<=t<240:exp[1-epoch%2]+=1
                    continue
                if m=='probe':continue
                if m=='both':
                    if t%20==0:exp=[v+1 for v in exp]
                    continue
                if t%20>=10:continue
                owner=m[-1] if m in ('one0','one1') else votes[epoch]
                dev=int(owner) if owner in ('0','1') else (t//20)%2
                exp[dev]+=1
            require(exp==[int(trace[i],21) for trace in q['gate']],name,i,exp)
            counts+=1
    require(counts==64000)
    print('Verified decision marks and',counts,'device exposure intervals in the reader.')

def check_pulses(folder,records):
    """Check every displayed intervention, not only one selected example."""
    page='单次干预对照.html'
    require(page in records)
    body=(folder/page).read_text(encoding='utf-8-sig')
    raw,=re.findall(r'<script id="pulseData" type="application/json">(.*?)</script>',body,flags=re.S)
    inputs=json.loads(raw)
    def source(filename,fields):
        path='data/'+filename+'.csv'
        require(path in records,path)
        with (folder/path).open(encoding='utf-8-sig',newline='') as f:
            rows=list(csv.DictReader(f,strict=True))
        d={tuple(z[k] for k in fields.split()):z for z in rows}
        require(len(d)==len(rows))
        return d
    original=source('43B/observations','input t w cpu')
    a=source('44A/paired','input t w cpu')
    b=source('44B/paired','layout t cpu')
    require(set(original)==set(a))
    visits=set()
    for stage,pairs in [('44A',a),('44B',b)]:
        ledger=source(stage+'/dose','input t arm')
        services=source(stage+'/service','input t arm src rw')
        for key,row in pairs.items():
            i,t,c=key[0],key[1],key[-1]
            w=key[2] if stage=='44A' else '100'
            require(inputs[i]['stage']==stage)
            frame=inputs[i]['entries'][t][w]
            unrolled=frame['counts'][int(c)]
            fields=['u','a','b0','b1','b01']
            if stage=='44A':
                fields+=['r0','r1']
                require(int(original[key]['b0'])==unrolled['pre'])
            for k in fields: require(int(row[k])==unrolled[k])
            for tag in (('b','r') if stage=='44A' else ('b',)):
                diff=100*(int(row[tag+'0'])-int(row[tag+'1']))
                expected='0' if diff>int(row['u']) else '1' if diff<-int(row['u']) else 'tie'
                require(unrolled['direction_'+tag]==expected)
            if w=='100':
                for arm in fields[1:]:
                    r=ledger[i,t,arm]
                    values=[int(r[v]) for v in ('n0','n1','video','forced_idle','natural_idle','replaced','slots')]
                    require(frame['service'][arm]==values and frame['residual'][arm]==int(r['residual']))
                    observed=services.get((i,t,arm,'c'+c,'R'))
                    required=[int(observed[v]) for v in ('total','hit','closed','conflict','wait_select_ps','wait_cmd_ps')] if observed else None
                    require(frame['reads'][arm][int(c)]==required)
            else:require(not frame['service'] and not frame['reads'] and not frame['residual'])
            visits.add((i,t,w,int(c)))
    present={(i,t,w,c) for i,inp in inputs.items() for t,k in inp['entries'].items()
             for w,m in k.items() for c in range(len(m['counts']))}
    require(present==visits and len(visits)==384)
    print('Verified all pulse counts, choices, residuals, grant and DRAM fields',len(visits),flush=True)

def check_book(folder,records):
    from html import unescape
    html=(folder/'实验报告.html').read_text(encoding='utf8')
    pages=re.findall(r'<article id="([^"]+)" data-md="([^"]+)">',html)
    names={unescape(name) for k,name in pages}
    keys={k for k,name in pages}
    require(len(names)==len(keys)==len(pages) and len(pages)>=33)
    require(names=={n for n in records if n.endswith('.md')},'unindexed report',names^{n for n in records if n.endswith('.md')})
    require(keys==set(re.findall(r'data-page="([^"]+)"',html)))
    require(keys==set(re.findall(r'<option value="([^"]+)"',html)))
    reader=(folder/'实验结果查询.html').read_text(encoding='utf8')
    raw,=re.findall(r'<script id="data" type="application/json">(.*?)</script>',reader,flags=re.S)
    data=json.loads(raw)
    available={r['k'] for tab in data['tabs'] for item in tab['choices'] for r in item['rows']}
    for url in re.findall(r'(?:href|src)="([^"]+)"',html):
        path=unescape(url)
        if path.startswith('#'):require(path[1:] in keys,path)
        elif '#' in path:
            filename,fragment=path.split('#')
            case,segment=fragment.split('/')
            require(filename=='实验结果查询.html' and filename in records and case in available
                    and segment.isdecimal() and 1<=int(segment)<=400,path)
        else:require(path in records,path)
    require('@@' not in html,'unfilled notebook')
    print('Verified offline book',len(names),'complete Markdown files, including dated notes')

def check_static(folder,records):
    check_reader(folder,records)
    check_pulses(folder,records)
    check_book(folder,records)
    counts={'links':0,'tables':0,'figures':0}
    for k in records:
        p=folder/k
        if k.endswith('.md'):
            for url in re.findall(r'!?\[[^\]]*\]\(([^)]+)\)',p.read_text(encoding='utf-8-sig')):
                if url.startswith(('http:', 'https:', '#')):continue
                target=(p.parent/unquote(url.strip('<>').split('#',1)[0])).resolve()
                require(target.is_relative_to(folder.resolve()) and target.relative_to(folder.resolve()).as_posix() in records,
                        'unbundled link',k,url)
                counts['links']+=1
        if k.endswith('.csv'):
            with p.open(encoding='utf-8-sig',newline='') as f:
                reader=csv.reader(f,strict=True)
                fields=next(reader)
                require(fields and len(fields)==len(set(fields)) and all(fields),k,'header')
                for i,r in enumerate(reader,2):require(len(r)==len(fields),k,i)
            counts['tables']+=1
        if k.endswith('.svg') and k.startswith('图表/'):
            e=ET.parse(p).getroot()
            require(e.tag.endswith('svg'),k)
            w,h=int(e.get('width')),int(e.get('height'))
            png=p.with_suffix('.png')
            require(png.relative_to(folder).as_posix() in records,k)
            with png.open('rb') as f:header=f.read(24)
            require(header[:8]==b'\x89PNG\r\n\x1a\n' and struct.unpack('>II',header[16:24])==(2*w,2*h),k)
            counts['figures']+=1
    print('Static checks',counts,flush=True)

def recompute(folder,records):
    with TemporaryDirectory(prefix='soc-4144-review-') as temp:
        tmp=Path(temp)
        for name in records:
            if (name.startswith('data/') or name.startswith('inputs/') or name.endswith('.md') or
                    (name.endswith('.py') and '/' not in name)):
                out=safe_path(tmp,name)
                out.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(folder/name,out)
        require(not (tmp/'复算').exists(),'nonempty review directory')
        run=subprocess.run([sys.executable,'-X','utf8','-B','reproduce.py'],cwd=tmp,encoding='utf8',
                           env={**os.environ,'PYTHONUTF8':'1','PYTHONIOENCODING':'utf-8'},capture_output=True)
        if run.returncode:raise RuntimeError(run.stdout+'\n'+run.stderr)
        print(run.stdout.rstrip())
        pages=('实验结果查询.html','单次干预对照.html','实验报告.html')
        expected={k:v for k,v in records.items() if k.startswith('复算/') or k.startswith('图表/') and k.endswith('.svg') or k in pages}
        result={p.relative_to(tmp).as_posix():digest(p) for prefix in ('复算','图表') for p in (tmp/prefix).rglob('*') if p.is_file()}
        for page in pages:result[page]=digest(tmp/page)
        require(result and set(result)==set(expected),'unexpected or omitted products',set(result)^set(expected))
        require(result==expected,'generated bytes changed',[k for k in expected if expected[k]!=result[k]])
        print('Byte-identical regenerated outputs',len(expected),flush=True)
    manifest(folder)

def verify(folder=ROOT):
    require(sys.version_info>=(3,10),'Python 3.10+ required')
    require(__debug__,'Do not disable assertions')
    m=manifest(folder)
    check_static(folder,m)
    recompute(folder,m)
    print('PASS. Compact evidence verified offline. Large desktop gem5 files were not executed or read here.')
if __name__=='__main__':verify()
