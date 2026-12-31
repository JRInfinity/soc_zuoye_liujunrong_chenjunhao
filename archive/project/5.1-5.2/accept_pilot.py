from scores import *
from archive_io import write_json,now
def approve():
    rows=collect(False)
    checked=[]
    names={r['case']:r for r in rows}
    for name,low,tiles in [('e75O-fixed28',5,42273),('e75HDn-fixed40',51,20844)]:
        s=names[name]
        assert (s['low_slices'],s['tiles'])==(low,tiles)
        c=next(c for c in mains() if c.name==name)
        chk=load(output(c)/'regression.json')
        assert chk['native_segments']==400 and chk['differences']==0
        assert s['isp_loss']==s['display_loss']==0
        checked.append(dict(**chk,observed_low=low,observed_tiles=tiles,low_limit_pass=s['pass40']))
    table(BATCH/'regression.csv',checked)
    assert names['e75O-force']['mask0_us']==5000==names['e75O-force']['mask1_us']
    for n in ['one0','one1','alt']:
        r=names['e75HDn-'+n]
        assert r['mask0_us']+r['mask1_us']==8000 and r['gate_idle']>0
    for c in probes():assert (official(c)/'functional.csv').is_file() and load(output(c)/'trace.json')['errors']==0
    write_json(BATCH/'regression.ok',dict(time=now(),checks=checked))
if __name__=='__main__': approve()
