"""Check where DRAM actually scheduled requests under the common fixed 28 setting."""
from checks import *
from directed import INPUTS,raw_fields
from statistics import mean

SUBJECTS=('cpu0.data','cpu2.data','npu0','npu1')

def evaluate():
    path=IN/'seal/fixed28_banks.csv'
    if not path.exists():path=IN/'44C/mapping_service.csv'
    source=load(path)
    expected={k+'-fixed28' for k in INPUTS}
    subset=[r for r in source if r['case'] in expected and r['source'] in SUBJECTS]
    require(set(indexed(subset,'case','source'))==set(it.product(expected,SUBJECTS)),path)
    launches=indexed(load('44C/summary.csv'),'case')
    volume=indexed(load('44C/dose.csv'),'case')
    out=[]
    for r in subset:
        name=r['case'];kind=r['source']
        config=launches[name]
        condition=config['input'];addr=config['addr']
        require(config['mode']=='fixed28' and int(config['period_cycles'])==28)
        reads=raw_fields(r['actual'],16)
        scheduled=int(r['scheduled'])
        require(sum(reads)==scheduled>0,name,kind)
        allow={int(x) for x in r['expected_banks'].split('|') if x!=''}
        require(all(0<=i<16 for i in allow))
        stray=sum(c for i,c in enumerate(reads) if i not in allow) if allow else ''
        require(str(stray)==r['outside'],name,kind,stray)
        if addr!='O' and kind=='cpu0.data':
            require(allow==({0} if addr.startswith('H') else set(range(8))))
        if kind.startswith('npu') and addr!='O':
            j=int(kind[-1])^int(addr.endswith('s'))
            require(allow=={j} and stray==0,name,kind)
        if kind.startswith('npu'):
            grant=int(volume[name]['n'+kind[-1]])
        else:grant=''
        out.append(dict(condition=condition,seed=config['seed'],hz=config['hz'],addr=addr,case=name,subject=kind,
             authorized=grant,scheduled=scheduled,service_minus_grants=scheduled-grant if grant!='' else '',
             active_bins=sum(1 for v in reads if v),largest_index=reads.index(max(reads)),
             largest_share=max(reads)/scheduled,rank0_bank0_share=reads[0]/scheduled,
             expected_banks=r['expected_banks'],outside=stray,
             **{'rank%d_bank%d'%divmod(i,8):v for i,v in enumerate(reads)}))
    out.sort(key=lambda v:(v['condition'],v['subject']))
    emit('44C/固定28的实测服务落点.csv',out)
    print('Mapped 80 fixed28 service records,',sum(r['scheduled'] for r in out),'scheduled read/write bursts,',
          sum(r['outside'] or 0 for r in out),'outside named sets')
    return out
if __name__=='__main__':evaluate()
