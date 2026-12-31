"""Build a standalone browser for the 42 real runs. No external requests."""
from common import *
def build(dest=T):
    files=defaultdict(list);exc=[]; transitions=defaultdict(Counter); vals=Counter()
    current=None
    with (dest/'windows.csv').open(newline='',encoding='utf8') as f:
        for r in csv.DictReader(f):
            c=r['case'];idx=int(r['idx'])
            if c!=current: assert idx==1;current=c
            assert idx==1+len(files[c])
            cores=[[int(r[f'cpu{i}_inst']),int(r[f'u_cpu{i}_inst']),int(r[f'cpu{i}_targets']),int(r[f'cpu{i}_wait']),int(r[f'cpu{i}_cross']),int(r[f'cpu{i}_cross_wait']),r[f'cpu{i}_phase']] for i in range(4)]
            files[c].append([int(r['mask']),int(r['valid_mask']),int(r['leader']),float(r['score']),int(r['alarm']),int(r['low_streak']),cores])
            if idx==400:continue
            if r['next_y']=='1' and int(r['low_streak']):
                exc.append({k:r[k] for k in ('case','base_case','idx','end_tick','score','leader','low_streak','mask','next_mask','cpu1_phase','cpu3_phase')})
            for scope in ['all',r['hz'],r['input'],r['case']]:
                group='in_window_switch' if 'mixed' in [r['cpu1_phase'],r['cpu3_phase']] else 'no_switch_inside'
                item=transitions[scope,group];j=int(r['alarm']);y=int(r['next_y']);z=int(r['y'])
                item.update(n=1,next_low=y,alerts=j,hits=y*j,current_ok=1-z,onsets=y*(1-z),onset_alerts=(1-z)*j,onset_hits=y*j*(1-z))
            for i in range(4):
                v=cores[i]
                vals['equiv']+=10*v[0]==9*v[1]
    assert len(files)==42 and all(len(r)==400 for r in files.values())
    assert sum(int(r['y1']) for r in records(dest/'compact.csv'))==len(exc)
    write(dest/'low_exceptions.csv',exc)
    write(dest/'switch_strata.csv',[dict(scope=k[0],observed=k[1],**v) for k,v in transitions.items()])
    data=dict(traces=files,cal=[[int(r['targets']),int(r['wait'])] for r in records(K/'calibration.csv')])
    template=(R/'viewer.template').read_text(encoding='utf-8')
    text=template.replace('__DATA__',json.dumps(data,separators=(',',':')))
    (dest/'viewer.html').write_bytes(text.encode())
    print('viewer',len(files),'cases;',len(exc),'low-wait exceptions')
if __name__=='__main__':build()
