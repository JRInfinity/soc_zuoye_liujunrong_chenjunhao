"""Compare return-to-chain DRAM observations with the exported RV64 cycle. This is not a retire trace."""
import struct,collections,sys
from verify import rows,js,R
from native_support import table
def main(path):
    reports=[]
    for s in rows(path/'summary.csv'):
        c=s['case'];key=int((R/s['run']/'command.txt').exists())
        assert key
        selector=next(int(r['code']) for r in rows(R/'manifest.csv') if r['case']==c)
        p=R/'validation'/f'selector{selector}'
        raw=(R/js(p/'pass.json')['folder']/'observed-dual.bin').read_bytes()
        assert raw[24:24+262144]==raw[24+262144:]
        seq=struct.unpack_from('<65536I',raw,24);order={ix:k for k,ix in enumerate(seq)}
        a=R/'analysis'/c/(R/s['run']).name
        obs=rows(a/'around_switch.csv');z=rows(a/'chain_checks.csv')
        group=lambda ev,chain:[r for r in obs if r['event']==str(ev) and r['chain']==str(chain)]
        at=int(z[0]['t0_ps'])
        previous=[r for r in group(1,0) if int(r['select_ps'])<=at]
        old=group(1,0)
        cold=group(1,1)
        restored=group(2,0)
        assert cold and restored and old and previous
        pos=lambda r:order[int(r['index'])]
        assert int(cold[0]['select_ps'])==int(z[0]['first_select']) and int(restored[0]['select_ps'])==int(z[1]['first_select'])
        reports.append(dict(case=c,selector=selector,old_pre_pos=pos(previous[-1]),old_last_pos=pos(old[-1]),residual=len(old)-len(previous),
           cold_pos=pos(cold[0]),returned_pos=pos(restored[0]),from_old_pre=(pos(restored[0])-pos(previous[-1]))%65536,
           from_old_last=(pos(restored[0])-pos(old[-1]))%65536,returned_idx=restored[0]['index'],returned_pa=restored[0]['pa'],
           returned_on_batch=int(pos(restored[0])%8==0)))
    table(path/'cursor.csv',reports)
    for k in ('residual','cold_pos','from_old_pre','from_old_last','returned_on_batch'):
        print(k,collections.Counter(t[k] for t in reports).most_common(6))
if __name__=='__main__':main(R/'interim'/sys.argv[1] if len(sys.argv)>1 else R)
