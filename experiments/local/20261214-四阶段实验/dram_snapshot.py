"""Rebuild one 100-us snapshot directly from the retained PC console text.

The source is Stage 3 C1, original phase, RT, attempt 02. This extraction is
independent of the subsequent 96-window parser. Aggregate access counts are
at the controller's input. Payload and total latency belong to scheduled bursts.
"""
from auditlib import ROOT,DATA,eq,keyed,write


def audit(draft=False):
    log=ROOT/'执行记录'
    names=('02D-原记数与实际命令-台式机回执.txt','02D-读写入队与安排传输.txt')
    m={}
    for name in names:
        for line in (log/name).read_text(encoding='utf-8-sig').splitlines():
            if not line.startswith('system.mem_ctrl.'):continue
            k,v,*_=line.split()
            k=k.removeprefix('system.mem_ctrl.')
            if k in m:assert m[k]==v
            m[k]=v
    integer=lambda k:int(m[k])
    banks=[]
    for i in range(16):
        rd,wr=(integer('dram.perBank'+dir+'Bursts::'+str(i)) for dir in ('Rd','Wr'))
        banks.append(dict(bank_index=i,read_bursts=rd,write_bursts=wr,bursts=rd+wr,bytes=(rd+wr)*64))
    assert sum(r['read_bursts'] for r in banks)==integer('dram.readBursts')
    assert sum(r['write_bursts'] for r in banks)==integer('dram.writeBursts')
    per=[]
    totals=[]
    for tag in ('Read','Write'):
        stem='requestor'+tag
        src={k.split('::')[1] for k in m if k.startswith(stem+'Bytes::')}
        for field in ('TotalLat','AvgLat','Accesses','Rate'):
            assert {k.split('::')[1] for k in m if k.startswith(stem+field+'::')}==src
        expected=({'cpu0.data','cpu1.data','cpu2.data','cpu3.data','npu0','npu1','stream1'} if tag=='Read'
                  else {'writebacks','npu0','npu1','stream0'})
        assert src==expected
        events=[]
        for device in sorted(src):
            count=integer(stem+'Accesses::'+device)
            payload=integer(stem+'Bytes::'+device)
            total=integer(stem+'TotalLat::'+device)
            assert count>0 and payload>0 and payload%64==0
            assert abs(total/count-float(m[stem+'AvgLat::'+device]))<0.00501
            eq(payload*10000,m[stem+'Rate::'+device])
            events.append(dict(owner=device,direction=tag,controller_accepted=count,
                              charged_payload_bytes=payload,full_burst_equivalent=payload//64,
                              accepted_minus_charged=count-payload//64,
                              latency_sum_ps=total,average_per_input_ns=total/count/1000,
                              average_per_scheduled_burst_ns=total/(payload//64)/1000,
                              bandwidth_GBps=payload/100000))
        per.extend(events)
        c=sum(row['controller_accepted'] for row in events)
        n=sum(row['full_burst_equivalent'] for row in events)
        data=sum(row['charged_payload_bytes'] for row in events)
        column=tag.lower()
        assert c==integer(column+'Bursts')==integer(column+'Reqs')
        assert n==integer('dram.'+column+'Bursts')
        assert data==n*64==integer('dram.dramBytes'+('Read' if tag=='Read' else 'Written'))
        assert c*64==integer('bytes'+('Read' if tag=='Read' else 'Written')+'Sys')
        if tag=='Read':assert sum(x['latency_sum_ps'] for x in events)==integer('dram.totMemAccLat')
        hits=integer('dram.'+column+'RowHits')
        assert 0<=hits<=n
        totals.append(dict(direction=tag,controller_accepted=c,scheduled_bursts=n,
                     scheduled_bytes=data,accepted_minus_scheduled=c-n,row_hits=hits,hit_rate=hits/n,
                     retry=integer('num'+('Rd' if tag=='Read' else 'Wr')+'Retry'),
                     queue_ns=integer('dram.totQLat')/n/1000 if tag=='Read' else '',
                     read_access_ns=integer('dram.totMemAccLat')/n/1000 if tag=='Read' else ''))
    assert integer('mergedWrBursts')==integer('servicedByWrQ')==0
    assert abs(totals[0]['queue_ns']*1000-float(m['dram.avgQLat']))<0.00501
    assert abs(totals[0]['read_access_ns']*1000-float(m['dram.avgMemAccLat']))<0.00501
    if not draft or (DATA/'dram_steps.csv').exists():
        first=keyed('dram_steps.csv',('phase','policy','slice'))['original','rt','1']
        assert int(first['read_bytes'])==totals[0]['scheduled_bytes']
        assert int(first['write_bytes'])==totals[1]['scheduled_bytes']
        assert int(first['rd_queue_ticks'])==integer('dram.totQLat')
        assert int(first['rd_den'])==integer('dram.readBursts')
        eq(first['queue_ns'],totals[0]['queue_ns'])
        eq(first['sum_GBps'],sum(r['bandwidth_GBps'] for r in per))
    if not draft or (DATA/'dram_first_pair.csv').exists():
        check=keyed('dram_first_pair.csv',('stage','case'))
        assert set(check)=={('2','original-original-rt'),('3','confirm1-original-rt')}
        skip={'stage','case','source_projection','raw_stats_sha256'}
        lhs,rhs=({f:v for f,v in r.items() if f not in skip} for r in check.values())
        assert lhs==rhs and lhs['observed_equal']=='1'
        assert int(lhs['end_tick'])-int(lhs['start_tick'])==100_000_000
        assert int(lhs['first_gate_tick'])-int(lhs['start_tick'])==16_000
        assert int(lhs['dma_slots'])==int(first['slots']) and int(lhs['dma_grants'])==4153
        assert int(lhs['rd_queue_ticks'])==integer('dram.totQLat')
        assert int(lhs['rd_latency_ticks'])==integer('dram.totMemAccLat')
        assert int(lhs['wr_merged'])==int(lhs['rd_forwarded'])==0
        for t,tag,size in zip(totals,('rd','wr'),(32,64),strict=True):
            get=lambda field:int(lhs[tag+'_'+field])
            assert get('accepted_bursts')==t['controller_accepted']
            assert get('accepted_bytes')==t['controller_accepted']*64
            assert get('retry')==t['retry']
            assert get('bursts')==t['scheduled_bursts'] and get('pending_delta')==t['accepted_minus_scheduled']
            for bound in ('min','max'):
                assert get('end_'+bound)==get('start_'+bound)+get('pending_delta')
                assert 0<=get('end_'+bound)<=size and 0<=get('start_'+bound)<=size
        if not draft or (DATA/'dram_ingress.csv').is_file():
            window=keyed('dram_ingress.csv',('stage','case'))
            for k,r in check.items():
                assert window[k]['stats_sha256']==r['raw_stats_sha256']
                for field in ('rd_start_min','rd_start_max','wr_start_min','wr_start_max'):
                    assert window[k][field]==r[field]
    write('dram_first_by_requestor.csv',per)
    write('dram_first_by_bank.csv',banks)
    write('dram_first_total.csv',totals)
    print('First C1 original RT snapshot: requestor totals, 16 bank counts and memory-side statistics match')
    return per,banks,totals


if __name__=='__main__':
    if not __debug__:raise RuntimeError('Use without -O')
    audit()
