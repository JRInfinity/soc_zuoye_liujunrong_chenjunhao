"""Python 3.10+, standard library. No writes, no simulation and no dependence on absolute paths."""
import argparse,hashlib,csv,itertools,gzip,io,json,sys
from pathlib import Path
from functools import lru_cache
from fractions import Fraction
from collections import Counter
root=Path(__file__).resolve().parent
def need(ok,*v):
    if not ok:raise ValueError(v)
def rows(path):
    with (root/path).open('r',encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
def jsondata(path):
    return json.loads((root/path).read_text(encoding='utf-8'))
def digest(p,gz=False):
    h=hashlib.sha256();n=0
    with (gzip.open if gz else open)(root/p,'rb') as f:
        for b in iter(lambda:f.read(2**20),b''): h.update(b);n+=len(b)
    return n,h.hexdigest()
def csvhash(path):
    buf=io.StringIO(newline='')
    with (root/path).open(encoding='utf-8-sig',newline='') as f: r=list(csv.reader(f))
    csv.writer(buf,lineterminator='\n').writerows(r)
    need(all(len(x)==len(r[0]) for x in r),path,'columns')
    return len(r)-1,len(r[0]),hashlib.sha256(buf.getvalue().encode()).hexdigest()
def paths(t):
    r=Path(t['run']); return Path('analysis')/r.parent.name/r.name
def inspect_ports(run,cmd):
    from configparser import ConfigParser
    cfg=ConfigParser(interpolation=None,strict=False)
    cfg.read(root/run/'config.ini',encoding='utf-8')
    def check(section,**expect):
        for name,value in expect.items():
            need(cfg[section][name]==str(value),str(run),section,name,cfg[section][name],value)
    check('system',cache_line_size=64)
    check('system.clk_domain',clock=1000)
    for i in range(4):
        core=f'system.cpu{i}'
        check(core,type='BaseO3CPU')
        check(core+'.isa',type='RiscvISA')
        for j,(key,size) in enumerate((('icache',16384),('dcache',65536))):
            check(core+'.'+key,size=size,mem_side=f'system.l2bus.cpu_side_ports[{2*i+j}]')
    check('system.l2bus',mem_side_ports='system.l2cache.cpu_side')
    check('system.l2cache',size=262144,mem_side='system.membus.cpu_side_ports[0]')
    check('system.membus',mem_side_ports='system.mem_ctrl.port')
    check('system.mem_ctrl',dram='system.mem_ctrl.dram')
    check('system.mem_ctrl.dram',addr_mapping='RoRaBaCoCh',ranks_per_channel=2,banks_per_rank=8,tCK=1250,device_rowbuffer_size=1024,devices_per_rank=8)
    check('system.dma_budget',real_time='true',borrow='false',dynamic='false',period_cycles=cmd[cmd.index('--budget-period')+1])
    for i in range(2):
        check('system.npu'+str(i),type='TileNpu',compute_cycles=256,max_in_flight=8,output_ring_tiles=64,
              reserved_pages=17,dma=f'system.membus.cpu_side_ports[{i+2}]')
        check('system.stream'+str(i),type='StreamDma',width=1920,height=1080,pixel_bytes=3,
              buffer_lines=3,phase=0,prefill=50000000,read=('false','true')[i],
              fps=cmd[cmd.index('--stream-fps')+1],dma=f'system.membus.cpu_side_ports[{i+4}]')
def check_slots(run,s):
    def items(stem):
        f=root/run/(stem+'.jsonl')
        with (open(f) if f.exists() else gzip.open(str(f)+'.gz','rt')) as h:return [json.loads(v) for v in h]
    edges=items('edges'); changes=items('switch_control')
    mode=s['mode']; nominal=int(s['initial_period'])
    calls=[]; nt=0
    for (t,a,m,_,_,p),(t1,b,m1,_,_,p1) in zip(edges,edges[1:]):
        mask=0;period=nominal
        if mode=='force':
            period=40 if 5000<=t<10000 else 28
            mask=1 if 15000<=t<20000 else 2 if 20000<=t<25000 else 0
        if t%20<int(s['block_us']):
            mask={'one0':1,'one1':2,'alt':1<<((t//20)%2)}[mode]
        need((m,p)==(mask,period)==(b[1],b[5]) and a[2]==b[2]==0,run,t,'requested switch')
        need(a[0]==25000000000+t*1000000 and b[0]==25000000000+t1*1000000,run,t,'timestamp')
        if (a[1],a[5])!=(m,p):
            new=a.copy();new[1]=m;new[5]=p;calls.append([t,a,new])
        diff=[v-u for u,v in zip(a,b)]
        n=diff[6]
        need(n==diff[7]+diff[8]+diff[9] and n==sum(diff[10:14])+diff[8],run,t,'scheduled')
        need(a[4]+p*1000*n==b[4] and (not b[4] or b[4]-p*1000<=b[0]<b[4]),run,t,'carried event')
        need(diff[16:18]==[0,0] and diff[12:14]==diff[20:22] and diff[9]==sum(diff[14:16]),run,t,'borrow or media')
        for i in (0,1):
            need(diff[10+i]==diff[14+i]+diff[18+i] and diff[18+i if m&(1<<i) else 14+i]==0,run,t,i,'mask')
        if n and b[4]-p*1000==b[0] and (m,p)!=(m1,p1):nt+=1
    need(changes==calls and nt==int(s['same_tick']) and edges[-1][0]==40000 and edges[0][0]==0,run,'action log')
def check_traces(accepted):
    requests=rejects=blocks=0
    for item in rows('trace_checks.csv'):
        c=item['case']
        p=paths({'run':accepted[c]['path']})
        req=rows(p/'requests.csv')
        done=rows(p/'tiles.csv')
        need(len(req)==408 and len(done)==20 and len(set((r['source'],r['id']) for r in req))==408,c,'trace length or IDs')
        for r in req:
            ready,grant,attempt,ok,resp=map(int,(r[n] for n in ('ready','grant','first_attempt','accepted','response')))
            need(ready<=grant==attempt<=ok<=resp and int(r['bytes'])==64,c,'event order')
            need(int(r['attempts'])-1==int(r['rejections'])==int(r['retries']) and r['final_state']=='response',c,'retry')
        for t in done:
            src=t['source']
            group=[v for v in req if v['source']==src and v['tile']==t['tile']]
            reads=[v for v in group if v['kind']=='input']
            writes=[v for v in group if v['kind']=='output']
            need(len(reads)==4 and len(writes)==16 and sorted(int(v['line']) for v in writes)==list(range(16)),c,'read/write lines')
            need(max(int(v['response']) for v in reads)<=int(t['compute_start']),c,'reads')
            need(int(t['compute_done'])==int(t['compute_start'])+256000 and all(v['ready']==t['compute_done'] for v in writes),c,'compute')
            need(max(int(v['response']) for v in writes)==int(t['release']) and t['complete']=='1',c,'release')
        for n in (0,1):
            need(sum(v['kind']=='weight' and v['source']=='system.npu'+str(n) for v in req)==4,c,'W')
        requests+=len(req);blocks+=len(done)
        rejs=sum(int(v['rejections']) for v in req)
        need(rejs==int(item['rejections']),c,'rejected')
        rejects+=rejs
    print('PASS | trace requests',requests,'rejections',rejects,'tile releases',blocks)
def check_banks(accepted):
    service=rows('service.csv')
    cells=0
    for c,it in accepted.items():
        if it['kind']=='smoke': continue
        src=root/'data/exports'/(c+'-'+it['attempt'])/'bank.csv.gz'
        cmp={(r['source'],r['rw']):r for r in service if r['case']==c}
        actual={k:[0]*16 for k in cmp}
        hits={k:[0]*3 for k in cmp}
        with gzip.open(src,'rt',encoding='utf-8') as f:
            lines=csv.reader(f);head=next(lines)
            need(head[3:11]==['source','direction','rank','bank','scheduled','hit','no_open','different_open'],c,'header')
            for r in lines:
                k=r[3],'RW'[int(r[4])]
                n,h,z,x=map(int,r[7:11])
                need(n==h+z+x,c,r[0],k,'classification')
                actual[k][8*int(r[5])+int(r[6])]+=n
                v=hits[k];v[0]+=h;v[1]+=z;v[2]+=x;cells+=1
        for k,r in cmp.items():
            need(actual[k]==list(map(int,r['actual'].split('|'))) and sum(actual[k])==int(r['scheduled']),c,k,'scheduled')
            need(hits[k]==[int(r[f]) for f in ('hit','closed','conflict')],c,k,'row states')
    print('PASS | per-source rank and bank increments',cells,'service rows',len(service))
def check_manifest(accepted,summary):
    fixed=rows('manifest-main.csv')
    extra=rows('manifest-extra.csv')
    need(len(fixed)==45 and len(extra)==45+len(jsondata('supplement.json')),'manifest lengths')
    ref={r['case']:r for r in extra}
    need(len(ref)==len(extra) and set(ref)==set(accepted),'manifest keys')
    need([r for r in extra if r['kind']!='extra']==fixed,'frozen rows')
    for k,v in zip([r for r in extra if r['kind']=='extra'],jsondata('supplement.json'),strict=True):
        need(all(k[n]==str(value) for n,value in v.items()),'extra parameters',k)
    need(set(summary)=={c for c,q in accepted.items() if q['kind']!='smoke'},'mix keys')
    for f in ['run_inputs.csv','replay_dependencies.csv']:
        for r in rows(f):
            need(digest(r['copy'])==(int(r['bytes']),r['sha256']),f,r['copy'])
    for c,q in accepted.items():
        entry=ref[c]
        run=Path(q['path'])
        meta=jsondata(run/'run.json')
        need(entry['kind']==q['kind'] and entry['seed']=='e' and run.parent.name==c and run.name==q['attempt'],c,'identity')
        need(meta['mode']==('cpu-only' if entry['mode']=='cpu-only' else 'performance'),c,'mode')
        need(meta['roi_start']==25000000000 and meta['roi_end']==25000000000+int(entry['window_us'])*1000000,c,'ROI')
        need(meta['mapping_layout']==('off' if entry['addr']=='O' else entry['addr']) and meta['dma_policy']=='rt',c,'layout')
        need(meta['dynamic_phase_us']==int(entry['phase']) and meta['blind_first_cpu3_us']==(50 if entry['layout']=='S' else 300),c,'program clock')
        need(meta['budget_period']==int(entry['period']) and meta['block_us']==int(entry['block']),c,'gate timing')
        need(meta['online_mode']==(entry['mode'] if entry['mode'] in ('alt','one0','one1','force') else None),c,'gate control')
        argv=jsondata(run/'receipt.json')['argv']
        need(argv[argv.index('--stream-fps')+1]==entry['hz'] and digest(run/'system_used.py')==digest('system_direction.py'),c,'program')
        if q['kind']=='smoke':continue
        s=summary[c]
        need(s['run']==q['path'] and s['base_run']==accepted[entry['base_case']]['path'],c,'path')
        for x,y in [('addr','addr'),('input','group'),('kind','kind'),('mode','mode'),('base_case','base_case'),('phase_us','phase'),('hz','hz'),('initial_period','period'),('layout','layout')]:
            need(s[x]==entry[y],c,x,y)
    for c in ('e75O-fixed28','e75HDn-fixed40','e75O-cpu-only','e75HDn-cpu-only'):
        prior=Path('prior_evidence')/c
        src=rows(prior/'segments_100us.csv')
        now=rows(paths(summary[c])/'segments_100us.csv')
        need(len(src)==len(now)==400 and len(src[0])==71,c,'old columns')
        for j,(a,b) in enumerate(zip(src,now)):need(all(a[n]==b[n] for n in a),c,j,'historical segment')
        for f in ('switches.tsv','mapping.json'):
            need(digest(prior/f)==digest(Path(summary[c]['run'])/f),c,'historical',f)
    print('PASS | manifest, paths, input bytes, schedules, 4 historical 400 x 71 segment comparisons')
@lru_cache(maxsize=10)
def get(p):return rows(p/'segments_100us.csv')
def verify():
    attempts=rows('attempts.csv')
    accepted={t['case']:t for t in attempts if t['selected']=='1'}
    summary={t['case']:t for t in rows('summary.csv')}
    check_manifest(accepted,summary)
    masks={v['case']:v['low_mask'] for v in rows('low_masks.csv')}
    need(len(accepted)==sum(x['selected']=='1' for x in attempts), 'duplicate selected')
    need(all(t['exit']=='0' for t in accepted.values()),'exit status')
    need(len(summary)==len(accepted)-2 and set(summary)==set(masks)=={x['case'] for x in rows('crosscheck.csv')},'summary and masks')
    need(sum(x['kind']=='main' for x in summary.values())==42,'main matrix')
    need(sum(x['kind']=='main' and x['mode']=='cpu-only' for x in summary.values())==6,'main denominators')
    need(sum(x['kind']=='extra' for x in summary.values())<=30,'supplemental cap')
    need(sum(int(t['errors']) for t in rows('functional.csv'))==0 and sum(int(t['elements']) for t in rows('functional.csv'))==65536,'function')
    need(len(rows('regression.csv'))==2 and all(v['differences']=='0' and v['native_segments']=='400' for v in rows('regression.csv')),'regressions')
    for c,q in accepted.items():
        run=Path(q['path'])
        need(digest(run/'command.txt')[1]==q['command_sha256'],c,'command')
        need(digest(run/'config.ini')[1]==q['config_sha256'],c,'configuration')
        receipt=jsondata(run/'receipt.json')
        inspect_ports(run,receipt['argv'])
        stats=next(x for x in receipt['raw'] if x['raw_file']=='stats.txt')
        need((int(q['stats_bytes']),q['stats_sha256'])==(stats['raw_bytes'],stats['raw_sha256']),c,'archived stats')
        if q['kind']=='smoke':
            import struct
            for i,f in enumerate(('matrices.in.bin','matrices1.in.bin')):
                raw=(root/run/('ring%d.bin'%i)).read_bytes()
                data=struct.unpack('<768b',(root/'model/input'/f).read_bytes())
                expect=[struct.pack('<256i',*(sum(data[k*16+b]*data[256*(j+1)+a*16+k] for k in range(16)) for a in range(16) for b in range(16))) for j in range(2)]
                need(len(raw)==64*1026 and set(raw[::1026])==set(range(64)),c,'ring')
                for pos in range(0,len(raw),1026):
                    j=raw[pos]%2
                    need(raw[pos+1]==j and raw[pos+2:pos+1026]==expect[j],c,'matrix',i,pos)
            continue
        t=summary[c];base=summary[t['base_case']]
        check_slots(run,t)
        need(t['input']==base['input'] and base['mode']=='cpu-only',c,'paired denominator')
        d=paths(t); a,b=get(d),get(paths(base))
        need(len(a)==len(b)==400,c,'length')
        def num(x,k):return int(x[k])
        low=[];ratio=[];short=[];tiles=[0,0]
        for z,(s,r) in enumerate(zip(a,b)):
            for v in (s,r):
                need(int(v['end_tick'])==25000000000+100000000*(z+1) and int(v['begin_tick'])==int(v['end_tick'])-100000000,c,'clock',z)
            mask=0
            for i in range(4):
                k='cpu%d_'%i
                x=num(s,k+'inst')*num(r,k+'cycles');y=num(r,k+'inst')*num(s,k+'cycles')
                need(x>0 and y>0,c,z,i)
                short.append(x/y)
                if 10*x<9*y:mask|=1<<i
                need(num(s,k+'native_miss_ticks')==num(s,k+'target_ticks'),c,'L1D latency',i,z)
                need(num(s,k+'cross_targets')<=num(s,k+'targets'),c,'L1D targets',i,z)
            low.append(mask)
            grants=0
            for i in range(4):
                k=f'device{i}_'
                new,accepted_req,reply,reject,retry,flight,pending=(num(s,k+f) for f in ('new','accept','response','rejected','retry','inflight_delta','retained_delta'))
                need(new-accepted_req==reject-retry==pending and accepted_req-reply==flight,c,'transport',z,i)
                grants+=new
            need(grants==num(s,'dma_budget.grants')==num(s,'dma_budget.slots')-num(s,'gate_idle')-num(s,'natural_idle'),c,'grants',z)
            for i in range(2):tiles[i]+=num(s,f'npu{i}.completedTiles')
        credit=rows(d/'credits.csv')
        need(len(credit)==800,c,'credit count')
        for z,v in enumerate(credit):
            i=z%2
            need(num(v,'npu')==i and num(v,'issued')==num(a[z//2],f'device{i}_new') and num(v,'issued')==20*num(v,'tiles')+num(v,'uncompleted_credit_delta'),c,'credits',z)
            if z>=2:
                def pending(r):return int(r['weight'])+int(r['partial_x'])+4*int(r['fetch_ahead'])+int(r['issued_y'])
                need(pending(v)-pending(credit[z-2])==num(v,'uncompleted_credit_delta'),c,'unfinished work',z)
        for i in range(4):
            k=f'cpu{i}_'
            for name,v in (('',a),('base_',b)):
                for key in ('inst','cycles'):
                    need(sum(num(s,k+key) for s in v)==num(t,name+k+key),c,'sum',i)
            q1=num(t,k+'inst')*num(t,'base_'+k+'cycles')
            q2=num(t,'base_'+k+'inst')*num(t,k+'cycles')
            ratio.append(Fraction(q1,q2))
        count=sum(map(bool,low))
        need(masks[c]==''.join(format(v,'x') for v in low) and int(t['low_slices'])==count and int(t['low_core_slices'])==sum(v.bit_count() for v in low),c,'low')
        need(int(t['longest_low_slices'])==max((len(list(gr)) for bad,gr in itertools.groupby(low,bool) if bad),default=0),c,'run length')
        need(min(short)==float(t['worst_100us']) and float(min(ratio))==float(t['min_ipc']),c,'IPC')
        need(tiles==[int(t['npu0_tiles']),int(t['npu1_tiles'])] and sum(tiles)==int(t['tiles']),c,'blocks')
        for k,stat in [('isp_loss','stream0.overflowLines'),('display_loss','stream1.underflowLines'),('isp_due','stream0.rasterLines'),('display_due','stream1.rasterLines'),('slots','dma_budget.slots'),('grants','dma_budget.grants')]:
            need(sum(num(s,stat) for s in a)==int(t[k]),c,k)
        if t['mode']!='cpu-only':
            ok=min(ratio)>=Fraction(9,10) and int(t['isp_loss'])==int(t['display_loss'])==0
            for k in (20,40,80,400):
                need((ok and count<=k)==bool(int(t['pass'+(str(k) if k<400 else '_unlimited')])),c,'decision',k)
    print('PASS | selected',len(accepted),'long cases',len(summary),'100us intervals',400*len(summary),'functional int32',65536,'regressions',2)
    print('PASS | exact paired CPU thresholds, low masks, four sources, corrected tile credits, video and slots')
def main():
    p=argparse.ArgumentParser()
    p.add_argument('--raw',action='store_true')
    args=p.parse_args()
    if (root/'manifest.csv').is_file():
        r=rows('manifest.csv')
        for v in r:need(digest(v['path'])==(int(v['bytes']),v['sha256']),v['path'])
        print('PASS | portable payload',len(r))
    for v in rows('csv_fingerprints.csv'):
        need(csvhash(v['file'])==(int(v['rows']),int(v['cols']),v['sha256']),v['file'])
    verify()
    selected={r['case']:r for r in rows('attempts.csv') if r['selected']=='1'}
    check_traces(selected)
    check_banks(selected)
    if args.raw:
        files=rows('raw_files.csv')
        from concurrent.futures import ThreadPoolExecutor
        def check_file(v):
            p=v['path']
            need(digest(p)==(int(v['bytes']),v['sha256']),p)
            if v['codec']=='gzip':
                need(digest(p,True)==(int(v['raw_bytes']),v['raw_sha256']),p,'decompressed')
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(check_file,files))
        print('PASS | raw files',len(files),'decoded bytes',sum(int(v['raw_bytes']) for v in files))
if __name__=='__main__': main()
