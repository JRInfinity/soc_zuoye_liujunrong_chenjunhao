"""Exploratory cross-check of simulator traffic against the executed loops.

The model does not map an individual CPU load to a particular DRAM command.
Instead this check puts executed instructions, completed tiles and scheduled
bytes on a common observation interval, with residuals reported explicitly.
"""
from collections import Counter
from fractions import Fraction
from statistics import mean,median
import re
from auditlib import ROOT,read,keyed,write,eq
from core_instructions import baselines


def bodies():
    def code(name):
        return (ROOT/'inputs'/name).read_text('utf-8')
    body=code('pointer_chase.S').split('\nchase:\n')[1].split('    xor a0')[0]
    assert [s.split()[0] for s in body.splitlines() if s.strip()]==['ld','addi','bnez']
    raw=code('streaming.S')
    op=raw.split('.macro visit offset')[1].split('.endm')[0]
    assert [x.split()[0] for x in op.splitlines() if x.strip()]==['ld','ld','add','sd']
    loop=raw.split('\nstream:\n')[1].split('    ret')[0]
    assert [int(n) for n in re.findall(r'visit (\d+)',loop)]==list(range(0,64,8))
    lines=[s.split()[0] for s in loop.splitlines() if s.strip()]
    assert lines==['visit']*8+['addi']*3+['bltu']
    return dict(pointer_chase=3,streaming=8*4+4)


def analyze():
    bodies_checked=bodies()
    den=baselines()
    observations=keyed('control_recovered_cores.csv',('stage','case','cpu'))
    reports=keyed('control_flow.csv',('stage','case'))
    actual=keyed('dram_sources.csv',('stage','case'))
    baseline=keyed('dram_low_by_core.csv',('stage','case'))
    work=[]
    inst_by_key={}
    traffic_by_key={}
    def append(k,source,program,direction,unit,units,factor,byte_count):
        assert byte_count>0 and byte_count%64==0 and units>0
        expected=units*factor
        obs=byte_count//64
        work.append(dict(stage=k[0],case=k[1],source=source,program=program,direction=direction,unit=unit,
                         work=units,scheduled_equiv=obs,scheduled_bytes=byte_count,bytes_per_unit=byte_count/units,
                         model_bytes_per_unit=float(64*factor),model_burst_equiv=float(expected),
                         residual_burst_equiv=float(obs-expected),residual_pct=float(100*(obs-expected)/expected)))
    for k,r in actual.items():
        base=k[0]=='base'
        b=k[1] if base else baseline[k]['baseline']
        swapped=b=='swapped-baseline-34ms'
        stream=(0,2) if swapped else (1,3)
        si=0
        for i in range(4):
            task='streaming' if i in stream else 'pointer_chase'
            if base:n=den[b][i]
            else:
                rec=observations[k+(str(i),)]
                assert int(rec['cycles'])==int(rec['base_cycles'])==34_000_000
                assert int(rec['base_inst'])==den[b][i]
                n=int(rec['inst'])
            u=int(r[f'cpu{i}_rd_bytes'])
            lines=3 if task=='streaming' else 1
            append(k,'cpu'+str(i),task,'read','instruction',n,Fraction(lines,bodies_checked[task]),u)
            inst_by_key[k,i]=n
            traffic_by_key[k,i]=u
            if i in stream:si+=n
        # Shared writebacks are one observed path. No per-CPU split is attempted.
        append(k,'writebacks','shared_writeback','write','two_stream_cores_instruction_sum',
               si,Fraction(1,bodies_checked['streaming']),int(r['wb_wr_bytes']))
        if base:continue
        for i in (0,1):
            t=int(reports[k][f'npu{i}_tiles'])
            for code,label,factor in [('rd','read',4),('wr','write',16)]:
                append(k,'npu'+str(i),'npu_'+label,label,'tile',t,Fraction(factor,1),int(r[f'npu{i}_{code}_bytes']))
    n_by_code=Counter(v['program'] for v in work)
    assert n_by_code==dict(pointer_chase=212,streaming=212,shared_writeback=106,npu_read=192,npu_write=192)
    summary=[]
    for kind,n in n_by_code.items():
        rows=[r for r in work if r['program']==kind]
        assert len({q['model_bytes_per_unit'] for q in rows})==1
        rec=dict(program=kind,n=n,unit=rows[0]['unit'],model_B_per_unit=rows[0]['model_bytes_per_unit'])
        for key in ('bytes_per_unit','residual_burst_equiv','residual_pct'):
            z=[r[key] for r in rows]
            rec.update({key+'_min':min(z),key+'_median':median(z),key+'_max':max(z)})
        summary.append(rec)
    readings=keyed('dram_cpu_sources.csv',('stage','case','cpu'))
    diffs=read('dram_owner_deltas.csv')
    pairs=[]
    each=[]
    src=keyed('dram_by_case.csv',('stage','case'))
    for row in diffs:
        if row['kind']!='C2_minus_confirm1':continue
        stage='3' if row['group']=='development' else '4A'
        l=stage,row['left']
        r=stage,row['right']
        assert row['both_pass']=='1' and baseline[l]['baseline']==baseline[r]['baseline']
        for field in ('group','fps','seed','phase','policy'):
            assert baseline[l][field]==baseline[r][field]
        case=dict(group=row['group'],stage=stage,c1=l[1],c2=r[1],fps=baseline[l]['fps'],seed=baseline[l]['seed'],
                  phase=baseline[l]['phase'],policy=baseline[l]['policy'])
        for i in range(4):
            lo=readings[l+(str(i),)]
            hi=readings[r+(str(i),)]
            assert lo['program']==hi['program']
            a,b=inst_by_key[l,i],inst_by_key[r,i]
            x,y=traffic_by_key[l,i],traffic_by_key[r,i]
            wait=float(hi['mixed_L1D_ns'])-float(lo['mixed_L1D_ns'])
            delta=100*(float(hi['ipc_ratio'])-float(lo['ipc_ratio']))
            eq(wait,row[f'cpu{i}_L1D_delta_ns'])
            assert y-x==int(row[f'cpu{i}_rd_delta_bytes'])
            # Multiplicative identity. This is an accounting decomposition only.
            per_inst_change=y*a/(x*b)-1
            eq(y/x,(b/a)*(1+per_inst_change))
            each.append(dict(**case,cpu=i,program=lo['program'],inst_c1=a,inst_c2=b,read_c1_bytes=x,read_c2_bytes=y,
                 L1D_c1_ns=lo['mixed_L1D_ns'],L1D_c2_ns=hi['mixed_L1D_ns'],L1D_delta_ns=wait,ipc_delta_pp=delta,
                 inst_change_pct=100*(b/a-1),read_change_pct=100*(y/x-1),
                 bytes_per_inst_c1=x/a,bytes_per_inst_c2=y/b,bytes_per_inst_change_pct=100*per_inst_change))
        diff={f:float(row[f]) for f in row if f.endswith('_delta_MBps')}
        for field in ('write_retry','queue_ns','npu_tiles','low_slices'):
            diff[field+'_delta']=float(src[r][field])-float(src[l][field])
        assert diff['npu_tiles_delta']==int(reports[r]['tiles'])-int(reports[l]['tiles'])
        pairs.append(dict(**case,**diff))
    assert len(pairs)==20 and len(each)==80
    assert all(v['inst_c2']<v['inst_c1'] and v['read_c2_bytes']<v['read_c1_bytes'] and
               v['L1D_delta_ns']>0 and v['ipc_delta_pp']<0 for v in each)
    stats=[]
    for label in ('development','unseen','regression','all'):
        selected=[q for q in pairs if label=='all' or q['group']==label]
        for field in diff:
            vals=[v[field] for v in selected]
            stats.append(dict(group=label,field=field,n=len(vals),negative=sum(n<0 for n in vals),positive=sum(n>0 for n in vals),
                     equal=vals.count(0),minimum=min(vals),mean=mean(vals),median=median(vals),maximum=max(vals)))
    write('dram_work_units.csv',work)
    write('dram_work_unit_summary.csv',summary)
    write('dram_core_changes.csv',each)
    write('dram_c2_deltas.csv',pairs)
    write('dram_c2_summary.csv',stats)
    print('Work and scheduled bytes:',len(work),'source windows;',len(each),'C1 / C2 CPU pairs.')
    return summary,pairs,each


if __name__=='__main__':
    if not __debug__:raise RuntimeError('No -O')
    analyze()
