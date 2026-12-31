#!/usr/bin/env python3
"""Read produced RV64 ELF/symbols and prove VA/load/deadline/read-loop facts."""
from pathlib import Path
import csv
import hashlib
import json
import struct

HERE=Path(__file__).resolve().parent
class ELF:
    def __init__(self,p):
        self.path=p;d=p.read_bytes();self.raw=d
        assert d[:6]==b"\x7fELF\x02\x01" and struct.unpack_from("<H",d,18)[0]==243
        shoff=struct.unpack_from("<Q",d,40)[0];ss,sn=struct.unpack_from("<HH",d,58)
        self.sections=[struct.unpack_from("<IIQQQQIIQQ",d,shoff+i*ss) for i in range(sn)];self.symbols={}
        for s in self.sections:
            if s[1]!=2:continue
            st=self.sections[s[6]];names=d[st[4]:st[4]+st[5]]
            for o in range(s[4],s[4]+s[5],s[9]):
                name,info,other,idx,value,size=struct.unpack_from("<IBBHQQ",d,o)
                label=names[name:names.find(b"\0",name)].decode()
                if label:self.symbols[label]=value
        ph=struct.unpack_from("<Q",d,32)[0];ps,pn=struct.unpack_from("<HH",d,54);self.loads=[]
        for i in range(pn):
            typ,flags,off,va,pa,fs,ms,align=struct.unpack_from("<IIQQQQQQ",d,ph+i*ps)
            if typ==1:self.loads.append(dict(va=va,offset=off,filesize=fs,memsize=ms,flags=flags))
    def read(self,va,n):
        for s in self.loads:
            if s["va"]<=va and va+n<=s["va"]+s["filesize"]:
                o=s["offset"]+va-s["va"];return self.raw[o:o+n]
        raise ValueError((va,n))
def main():
    entries=[]
    for name,probe in (("pointer-dual",False),("pointer-dual-probe",True)):
        e=ELF(HERE/name)
        deadline=struct.unpack("<8Q",e.read(e.symbols["deadline_pairs"],64))
        assert deadline==(35000000,55000000,30000000,60000000,40000000,50000000,35370000,55370000)
        intersection=[s for s in e.loads if s["va"]<0x60800000 and s["va"]+s["memsize"]>0x60000000]
        if probe:assert len(intersection)==1 and intersection[0]["va"]==0x60000000 and intersection[0]["memsize"]==8*1024**2
        else:assert not intersection
        ld,addi,branch,rpns=struct.unpack("<4I",e.read(e.symbols["chase"],16))
        assert ld==0x0002b283 and addi==0xfff30313
        assert branch&0x707f==0x1063 and (branch>>15)&31==6 and (branch>>20)&31==0
        assert rpns==0x0e00007b
        entries.append(dict(file=name,bytes=len(e.raw),sha256=hashlib.sha256(e.raw).hexdigest(),
            main=int(not probe),high_va_loads=len(intersection),chase_pc=hex(e.symbols["chase"]),
            inner_instructions_per_read=3,reads_per_poll=8,deadline_bytes_sha256=hashlib.sha256(e.read(e.symbols["deadline_pairs"],64)).hexdigest(),
            order_va=hex(e.symbols["order"]),node_count=65536,node_bytes=64,pass_static=1))
    with (HERE/"elf_audit.csv").open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,entries[0],lineterminator="\n");w.writeheader();w.writerows(entries)
    print(json.dumps(dict(elfs=2,pass_static=True,main_high_va_loads=0,probe_high_va_bytes=8*1024**2),indent=2))
if __name__=="__main__":main()
