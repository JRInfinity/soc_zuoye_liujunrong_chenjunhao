#!/usr/bin/env python3
"""Read-only ELF proof after the 5.5 epoch correction."""

from hashlib import sha256
from pathlib import Path
import csv
import struct
import sys


BATCH=Path(__file__).resolve().parent.parent


def load_sections(path):
    data=path.read_bytes()
    ident,_,machine,version,entry,_,sec,flags,_,_,_,size,count,strings=struct.unpack_from("<16sHHIQQQIHHHHHH",data)
    assert ident[:6]==b"\x7fELF\x02\x01" and machine==243 and version==1
    section=[struct.unpack_from("<IIQQQQIIQQ",data,sec+i*size) for i in range(count)]
    _,_,_,_,start,n,*_=section[strings]
    names=data[start:start+n]
    result={}
    for index,kind,props,va,offset,n,*_ in section:
        if props&2 and kind!=8:
            label=names[index:names.index(b"\0",index)].decode("ascii")
            result[label]=va,data[offset:offset+n]
    return data,(entry,flags),result


def proof():
    paths=[BATCH/"engineering"/"pointer-dual",BATCH/"inputs"/"dual-main",
           BATCH/"inputs"/"blind-A",BATCH/"inputs"/"phase-main"]
    (d0,h0,s0),(d1,h1,s1),(g0,j0,t0),(g1,j1,t1)=[load_sections(p) for p in paths]
    assert h0==h1 and s0.keys()==s1.keys() and len(s0[".rodata"][1])==64
    expected=(35_000_000,55_000_000,30_000_000,60_000_000,40_000_000,50_000_000,35_370_000,55_370_000)
    assert struct.unpack("<8Q",s0[".rodata"][1])==expected
    assert s0[".rodata"][0]==s1[".rodata"][0]
    assert struct.unpack("<8Q",s1[".rodata"][1])==tuple(x+5_000_000 for x in expected)
    assert all(s0[a]==s1[a] for a in s0 if a!=".rodata")
    assert j0==j1 and t0.keys()==t1.keys() and all(t0[a]==t1[a] for a in t0 if a!=".text")
    pc,old=t0[".text"]
    dest,new=t1[".text"]
    assert pc==dest and len(old)==len(new)
    before=[x[0] for x in struct.iter_unpack("<I",old)]
    after=[x[0] for x in struct.iter_unpack("<I",new)]
    diff=[i for i,(a,b) in enumerate(zip(before,after,strict=True)) if a!=b]
    assert len(diff)==2 and diff[1]==diff[0]+1
    def decode(words):
        high,low=(words[i] for i in diff)
        assert high&0xfff==((21<<7)|0x37)
        assert low&0xfffff==((21<<15)|(21<<7)|0x1b)
        offset=low>>20
        return (high&0xfffff000)+((offset+2048)%4096-2048)
    assert (decode(before),decode(after))==(25_000_000,30_000_000)
    out=csv.writer(sys.stdout,lineterminator="\n")
    out.writerow(("firmware","file","bytes","sha256","text_sha256","meaning"))
    for p,elf,sec,description in zip(paths,(d0,d1,g0,g1),(s0,s1,t0,t1),
                                   ("dual_25ms","dual_30ms_deadline_rodata_only","phase_25ms","phase_30ms_s5_immediate_only"),strict=True):
        out.writerow((p.name,p.relative_to(BATCH).as_posix(),len(elf),sha256(elf).hexdigest(),sha256(sec[".text"][1]).hexdigest(),description))


if __name__=="__main__":
    proof()
