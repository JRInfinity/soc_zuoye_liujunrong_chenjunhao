"""Cross-read the desktop contrast tables against independently reduced integers in 4.4C."""
from checks import *
from directed import INPUTS,MODES
from statistics import median
from fractions import Fraction
from compare import fits

CONTROLS={
    'probe':('fixed24',),'neutral':('probe','alt'),
    'active':('neutral','fixed24','alt'),'bank':('alt',),
    'both':('alt',),'one0':('one1',)
}

def compare_record(row,values):
    for field,expected in values.items():
        if expected=='':
            require(row[field]=='',field,row[field])
        elif type(expected) is int:
            require(int(row[field])==expected,field,row[field],expected)
        else:eq(row[field],expected,tol=1e-12)

def contrast(a,b):
    require(a['condition']==b['condition'] and a['mode']!=b['mode'])
    close=int(100*abs(a['npu_grants']-b['npu_grants'])<=b['npu_grants'])
    paired=int(a['primary'] and b['primary'])
    return dict(npu_requests_new=a['npu_grants'],npu_requests_reference=b['npu_grants'],
      npu_request_delta=a['npu_grants']-b['npu_grants'],npu_requests_within_1pct=close,
      tiles0_delta=a['tiles0']-b['tiles0'],tiles1_delta=a['tiles1']-b['tiles1'],
      total_tiles_delta=a['tiles']-b['tiles'],min_ipc_delta=a['rmin']-b['rmin'],
      gap0_delta_us=a['gap0']-b['gap0'],gap1_delta_us=a['gap1']-b['gap1'],
      low_slice_delta=a['low']-b['low'],new_pass=a['primary'],ref_pass=b['primary'],
      new_isp_loss=a['isp_loss'],new_display_loss=a['display_loss'],ref_isp_loss=b['isp_loss'],
      ref_display_loss=b['display_loss'],both_pass=paired,
      paired_total_pct=100*(a['tiles']-b['tiles'])/b['tiles'] if paired else '')

def pair_tables(runs):
    db=indexed(runs,'condition','mode')
    conditions=indexed(load('44C/contrasts.csv'),'input','new','reference')
    totals=indexed(load('44C/contrast_totals.csv'),'new','reference')
    require(len(conditions)==180 and len(totals)==9)
    for a,refs in CONTROLS.items():
        for b in refs:
            part=[]
            for c in INPUTS:
                result=contrast(db[c,a],db[c,b])
                compare_record(conditions[c,a,b],result)
                part.append(result)
            fields=lambda k:[z[k] for z in part]
            compare_record(totals[a,b],dict(conditions=len(part),flow_close=sum(fields('npu_requests_within_1pct')),
                common_pass=sum(fields('both_pass')),gain=sum(fields('tiles0_delta')),gain_peer=sum(fields('tiles1_delta')),
                median_total_delta=median(fields('total_tiles_delta')),median_min_ipc_delta=median(fields('min_ipc_delta')),
                median_short_delta=median(fields('low_slice_delta')),
                median_gap0_delta_us=median(fields('gap0_delta_us')),median_gap1_delta_us=median(fields('gap1_delta_us')),
                both_pass_win=sum(r['both_pass'] and r['total_tiles_delta']>0 for r in part),
                both_pass_loss=sum(r['both_pass'] and r['total_tiles_delta']<0 for r in part)))

def direction_tables(swaps):
    cross=indexed(load('44C/swap_direction.csv'),'seed','hz','layout','cpu')
    db=indexed(load('44C/summary.csv'),'input','mode')
    require(len(cross)==len(swaps)==32)
    for d in swaps:
        n,s=d['Xn'],d['Xs']
        cpu=d['cpu'];col=f'cpu{cpu}_inst'
        a,b=d['n'],d['s']
        get=lambda c,m:int(db[c,m][col])
        u=get(a,'cpu-only')
        require(u==get(b,'cpu-only'))
        record=dict(cpu_only=u,n_delta_pp=n*100,s_delta_pp=s*100,reverse=int(n*s<0),
            both_over_1pp=int(n*s<0 and min(abs(n),abs(s))>Fraction(1,100)))
        for where in ('n','s'):
            for mode in ('one0','one1'):record[where+'_'+mode]=get(d[where],mode)
        compare_record(cross[d['seed'],str(d['hz']),d['layout'],str(cpu)],record)

def tables(runs):
    bymode=indexed(load('44C/modes.csv'),'mode')
    byaddr=indexed(load('44C/address_strata.csv'),'addr','mode')
    require(set(bymode)==set(MODES)-{'cpu-only'} and len(byaddr)==65)
    def base(rows):
        return dict(conditions=len(rows),joint=sum(z['primary'] for z in rows),
                    short_target=sum(z['low']<=40 for z in rows),median_min_ipc=median(z['rmin'] for z in rows))
    for key,part in group(runs,'mode').items():
        require(len(part)==20)
        compare_record(bymode[key],dict(**base(part),both_targets=sum(fits(z,10) for z in part),
            video_loss_conditions=sum(z['isp_loss']+z['display_loss']>0 for z in part),
            worst_min_ipc=min(z['rmin'] for z in part),median_low_slices=median(z['low'] for z in part),
            npu_tiles_min=min(z['tiles'] for z in part),npu_tiles_median=median(z['tiles'] for z in part),
            npu_tiles_max=max(z['tiles'] for z in part)))
    for key,part in group(runs,'addr','mode').items():
        require(len(part)==4)
        compare_record(byaddr[key],dict(**base(part),video_loss=sum(z['isp_loss']+z['display_loss'] for z in part),
                   median_tiles=median(z['tiles'] for z in part)))

def test():
    x=dict(mode='bank',condition='x',n=400,rmin=.91,low=44,primary=1,tiles0=45,tiles1=55,tiles=100,
           npu_grants=1000,isp_loss=0,display_loss=0,gap0=4.7,gap1=4.9)
    y=dict(x,mode='alt',npu_grants=1010,tiles=115,tiles0=60,low=35)
    ok=contrast(y,x)
    require(ok['npu_requests_within_1pct'] and ok['both_pass'] and ok['paired_total_pct']==15 and not fits(x,10))
    bad=contrast(dict(y,npu_grants=1011,primary=0,isp_loss=1),x)
    require(bad['both_pass']==0 and bad['paired_total_pct']=='' and not bad['npu_requests_within_1pct'])
    print('Checked 1% request tolerance and separated primary and short-window acceptance.')

def common(runs):
    db=indexed(runs,'condition','mode')
    actual=indexed(load('44C/common_pass.csv'),'new','reference','addr')
    pairs=(('bank','alt'),('active','neutral'),('active','alt'),('bank','fixed36'),
           ('active','fixed36'),('alt','fixed36'),('both','fixed36'),('fixed36','fixed40'))
    require(len(actual)==48)
    for a,b in pairs:
        for layout in ('all','HDn','HDs','O','SDn','SDs'):
            rows=[(db[k,a],db[k,b]) for k,v in INPUTS.items() if layout=='all' or v[-1]==layout]
            useful=[(x,y) for x,y in rows if x['primary'] and y['primary']]
            strict=[(x,y) for x,y in useful if x['target'] and y['target']]
            med=lambda f:median(f(x,y) for x,y in useful) if useful else ''
            ref=dict(conditions=len(rows),both_joint=len(useful),both_joint_and_short=len(strict),
                gain_any=sum(x['tiles']>y['tiles'] for x,y in useful),
                loss_any=sum(x['tiles']<y['tiles'] for x,y in useful),
                common_median_delta_tiles=med(lambda x,y:x['tiles']-y['tiles']),
                common_median_delta_pct=med(lambda x,y:100*(x['tiles']-y['tiles'])/y['tiles']),
                common_short_delta=med(lambda x,y:x['low']-y['low']))
            compare_record(actual[a,b,layout],ref)
    print('Matched 48 occupied and empty joint-constraint comparisons.')

def verify(runs,swaps):
    pair_tables(runs)
    direction_tables(swaps)
    tables(runs)
    common(runs)
    print('Cross-checked desktop 4.4C contrasts: 180 pairs, 9 totals, 32 swaps, 13 modes and 65 strata.')
if __name__=='__main__':test()
