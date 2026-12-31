# Read-only dependencies, replay provenance and A1/A2 relative alignment
from plan import *
from archive_io import digest,now
from native_support import table,open_raw,csv_rows
import shutil,subprocess
from run import official
def provenance():
    root=Path.home()/PREV.name
    h=(BATCH/'upstream')
    rows=[]
    def snap(p,key,expected=None):
        dest=h/key;dest.parent.mkdir(exist_ok=True,parents=True)
        n,s=digest(p)
        if expected:assert s==expected,(p,s,expected)
        if not dest.exists():shutil.copyfile(p,dest)
        assert digest(dest)==(n,s)
        rows.append(dict(source=str(p),relative=str(dest.relative_to(BATCH)),bytes=n,sha256=s))
    for line in (PREV/'model/sha256.txt').read_text().splitlines():
        sha,key=line.split()
        src=PREV/key
        if key.startswith('model/board/') and 'caches.py' not in key:src=root/'soc_final_npu'/Path(key).name
        if key.startswith('model/mem/'):src=root/'gem5/src'/key[6:]
        if key=='model/caches.py':src=root/'gem5/configs/learning_gem5/part1/caches.py'
        snap(src,key,sha)
    for key in ('mem_ctrl.diff','build.sreAowSl/command.txt','build.sreAowSl/gem5.sha256','build.sreAowSl/exit.txt','build.sh','isolate.sh'):
        snap(PREV/key,'build/'+key)
    snap(PROJECT/'check_run.py','check_run.py')
    for key in ('system_direction.py','bank_control.py','direction_driver.py','address_layout.py','schedule.py','upstream/calibration.csv'):
        snap(PREV/key,'55/'+key);snap(OLD/key,'54C/'+key)
    for p in (BATCH/'engineering/bin').iterdir():
        if p.is_file():
            assert p.stat().st_size>0
    table(h/'versions.csv',rows)
    commit=subprocess.check_output(['git','-C',str(root/'gem5'),'rev-parse','HEAD'],text=True).strip()
    (h/'version.txt').write_text(now()+'\n'+commit+'\n'+(PREV/'build.sreAowSl/gem5-build-info.txt').read_text().split('build options:')[0]+str(BINARY)+'\n'+digest(BINARY)[1]+'\n')
def phase():
    d=BATCH/'stages/A'
    r=[]
    for c in mains()[:6]:
        b=next(z for z in mains() if z.name==c.name.replace('A1-','A2-'))
        pa=official(c);pb=official(b)
        a1,a2=[json.loads((p/'run.json').read_text()) for p in (pa,pb)]
        def read(p):
            with open_raw(p,'probe.jsonl') as f:return [json.loads(x) for x in f]
        def phase(p):return list(csv.DictReader((p/'switches.tsv').open(),delimiter='\t'))
        x,y=read(pa),read(pb)
        assert (pa/'mapping.json').read_bytes()==(pb/'mapping.json').read_bytes()
        assert a1['binaries'][::2]==a2['binaries'][::2] and a1['roi_start']+5*10**9==a2['roi_start']
        assert a1['roi_start']-a1['dma_launch_tick']==a2['roi_start']-a2['dma_launch_tick']==50*US
        sortedm=lambda p:sorted(phase(p),key=lambda m:(m['cpu'],int(m['phase_index'])))
        xx,yy=sortedm(pa),sortedm(pb)
        assert len(xx)==len(yy)==162
        assert all(int(t['target_tick'])+5*10**9==int(u['target_tick']) for t,u in zip(xx,yy))
        same=lambda l,m:sum(t[l]==u[l] for t,u in zip(x,m))
        r.append(dict(a=c.name,b=b.name,same_mapping=1,same_guest_chase=1,warmup_us=50,phase_targets=162,video_due_mismatch=sum(o[0]!=p[0] for s,t in zip(x,y) for o,p in zip(s['stream'],t['stream'])),max_phase_error_delta_ps=max(abs(int(l['error_ps'])-int(h['error_ps'])) for l,h in zip(xx,yy)),changed_marker_error=sum(1 for l,h in zip(xx,yy) if l['error_ps']!=h['error_ps']),initial_turn_a=x[0]['gate'][3],initial_turn_b=y[0]['gate'][3],initial_npu_tiles_a='|'.join(str(v[2]) for v in x[0]['npu']),initial_npu_tiles_b='|'.join(str(v[2]) for v in y[0]['npu']),start_queues_a='|'.join(map(str,x[0]['memory'][1:4])),start_queues_b='|'.join(map(str,y[0]['memory'][1:4])),initial_isp_display_match=int(all(v[:-1]==w[:-1] for v,w in zip(x[0]['stream'],y[0]['stream']))),same_cpu_snapshots=same('cpu',y),same_bank_snapshots=same('banks',y)))
    assert sum(f['video_due_mismatch'] for f in r)==0
    table(d/'epoch_audit.csv',r)
if __name__=='__main__':phase();provenance()
