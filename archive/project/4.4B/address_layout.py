"""One-channel RoRaBaCoCh and checked real 4 KiB page maps."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import struct

PAGE=4096
STRIDE=8192
BANKS=8
RANKS=2
ROW_STRIDE=STRIDE*BANKS*RANKS
VA=0x60000000
CPU_PAGES=1024
POOL_PAGES=20480
NPU_POOL_PAGES=2048
FIRST_BANK=0
SECOND_BANK=1
RANK=0

def decode(pa):
    upper,off=divmod(pa,STRIDE)
    upper,bank=divmod(upper,BANKS)
    row,rank=divmod(upper,RANKS)
    return row,rank,bank,off

def encode(row,rank,bank,off):
    assert 0<=off<STRIDE and 0<=bank<BANKS and 0<=rank<RANKS
    pa=((row*RANKS+rank)*BANKS+bank)*STRIDE+off
    assert decode(pa)==(row,rank,bank,off)
    return pa

def align_row(pa):
    return (pa+ROW_STRIDE-1)//ROW_STRIDE

def page_hash(pages):
    return sha256(struct.pack("<"+"Q"*len(pages),*pages)).hexdigest()

def addresses(layout, base):
    assert base%PAGE==0
    start=align_row(base)
    npu_end=base+NPU_POOL_PAGES*PAGE
    stop=base+POOL_PAGES*PAGE
    p=[encode(start+j,RANK,FIRST_BANK,0) for j in range(17)]
    relation=layout[1]
    q=[encode(start+j+(0 if relation=="R" else 17),RANK,
              SECOND_BANK if relation=="D" else FIRST_BANK,PAGE) for j in range(17)]
    cpu_start=align_row(npu_end)
    # The same row number and half-row offset are assigned to a virtual page in S and H.
    cpu=[encode(cpu_start+j//2,RANK,FIRST_BANK if layout[0]=="H" else (j//2)%BANKS,
                PAGE*(j%2)) for j in range(CPU_PAGES)]
    assert base<=min(p+q) and max(p+q)+PAGE<=npu_end<=min(cpu) and max(cpu)+PAGE<=stop
    assert len(set(p+q+cpu))==34+CPU_PAGES
    return (p,q,cpu) if layout[2]=="n" else (q,p,cpu)

def configure(layout,npus,system,cpus,out,verify=False):
    original=[int(npu.physicalBase()) for npu in npus]
    actual=[[p+j*PAGE for j in range(17)] for p in original]
    meta=dict(layout=layout,original=original,pool_base=0,pool_pages=0,npu_pool_pages=0,
              npu_pages=actual,cpu_pages=[],cpu_va=0,cached=False)
    if layout=="off":
        return meta
    dram=system.mem_ctrl.dram
    assert str(dram.addr_mapping)=="RoRaBaCoCh"
    assert int(dram.ranks_per_channel)==RANKS and int(dram.banks_per_rank)==BANKS
    assert int(dram.device_rowbuffer_size)*int(dram.devices_per_rank)==STRIDE
    assert int(system.mem_ranges[0].start)==0
    if layout!="contiguous":
        base=int(npus[0].trialPoolBase())
        assert base%PAGE==0 and base+POOL_PAGES*PAGE<=int(system.mem_ranges[0].size())
        rows=addresses(layout,base)
        actual=[rows[0],rows[1]]
        cpu=rows[2]
        process=cpus[0].workload[0]
        for j,p in enumerate(cpu):
            if not process.map(VA+j*PAGE,p,PAGE,True):
                raise RuntimeError(f"CPU0 cached map failed for page {j}: {p:#x}")
        meta.update(pool_base=base,pool_pages=POOL_PAGES,npu_pool_pages=NPU_POOL_PAGES,
                    npu_pages=actual,cpu_pages=cpu,cpu_va=VA,cached=True,cpu_map_sha256=page_hash(cpu))
    npus[0].setPageLayout(npus[1],*actual)
    assert [list(x.mappedPages()) for x in npus]==actual
    assert [int(x.physicalBase()) for x in npus]==[pages[0] for pages in actual]
    return meta
