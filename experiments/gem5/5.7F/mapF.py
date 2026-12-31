"""Second guest address space and offline marker annotation. No governor interface."""
from addrF import ROW_STRIDE, addresses, page_hash, VA, PAGE, decode
def map_second(system,cpus,m,bank):
    assert m['layout']=='B1024_000' and m['cached'] and m['cpu_va']==VA
    assert bank in (0,1)
    _,_,first=addresses(('B1024_000','B000_1024')[bank],m['pool_base'])
    pages=[p+512*ROW_STRIDE for p in first]
    assert min(map(lambda v:decode(v)[0],pages))>max(map(lambda v:decode(v)[0],m['cpu_pages']))
    all_pages=sum(m['npu_pages'],[])+m['cpu_pages']+pages
    assert len(set(all_pages))==len(all_pages)==2082
    assert max(all_pages)+PAGE<=m['pool_base']+PAGE*m['pool_pages']<=int(system.mem_ranges[0].size())
    assert all(p%PAGE==0 and decode(p)[1:3]==(0,bank) for p in pages)
    assert cpus[2].workload[0].pid!=cpus[0].workload[0].pid
    for j,p in enumerate(pages):
        if not cpus[2].workload[0].map(VA+j*PAGE,p,PAGE,True):
            raise RuntimeError('CPU2 cached map failed on page '+str(j))
    m.update(cpu2_pages=pages,cpu2_va=VA,cpu2_cached=True,cpu2_map_sha256=page_hash(pages))
def mark_target(binary,epoch_ns,k):
    span,first,start={'D200':(200,200,0),'D800':(800,800,0),'D375':(375,175,0),'R375':(375,175,1)}[binary]
    offset=first+(k-1)*span if k else 0
    assert 0<=offset<40000
    return epoch_ns*1000+offset*1000000, ('compute','stream')[(k+start)%2]
