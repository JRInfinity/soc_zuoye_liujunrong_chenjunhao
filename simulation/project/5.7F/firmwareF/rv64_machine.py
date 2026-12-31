#!/usr/bin/env python3
"""Independent RV64IM machine-code functional tests. No gem5, no host timing claim."""
import csv,hashlib,json,re,struct,time
from pathlib import Path
HERE=Path(__file__).resolve().parent
MASK=(1<<64)-1
def sx(x,b):return x-(1<<b) if x&(1<<(b-1)) else x
def sha(x):return hashlib.sha256(x).hexdigest()
def table(path,rows):
    with path.open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n');w.writeheader();w.writerows(rows)
def elf(name):
    data=(HERE/name).read_bytes();assert data[:6]==b'\x7fELF\x02\x01' and struct.unpack_from('<H',data,18)[0]==243
    entry,off=struct.unpack_from('<QQ',data,24);sz,n=struct.unpack_from('<HH',data,54)
    seg=[]
    for i in range(n):
        typ,fl,o,va,pa,ln,mem,al=struct.unpack_from('<II6Q',data,off+i*sz)
        if typ==1:seg.append((fl,o,va,ln,mem))
    assert entry==0x100e8 and len(seg)==2 and seg[1]==(6,0x200,0x11200,0,0x440000)
    assert seg[0][0:3]==(5,0,0x10000) and seg[0][3]==seg[0][4]<0x1000
    code={i:struct.unpack_from('<I',data,i-0x10000)[0] for i in range(entry,0x10000+seg[0][3],4)}
    dis=(HERE/(name+'.objdump.txt')).read_text()
    syms={n:int(v,16) for v,n in re.findall(r'^([0-9a-f]+) <([^>]+)>:',dis,re.M)}
    return data,code,syms
class Machine:
    def __init__(self,code):
        self.code=code;self.pc=0x100e8;self.r=[0]*32;self.mem=[(0x11200,bytearray(0x440000)),(0x60000000,bytearray(0x400000))]
        self.steps=0;self.marks=[];self.clock_ns=29990000;self.rpns_step=10000;self.loads=0;self.stores=0;self.exit=False
    def addr(self,a,n):
        for base,buf in self.mem:
            if base<=a and a+n<=base+len(buf):return buf,a-base
        raise AssertionError(('unmapped access',hex(self.pc),hex(a),n))
    def load(self,a,n):
        b,o=self.addr(a,n);return int.from_bytes(b[o:o+n],'little')
    def store(self,a,n,v):
        b,o=self.addr(a,n);b[o:o+n]=(v&((1<<(n*8))-1)).to_bytes(n,'little')
    def step(self):
        pc=self.pc;ins=self.code[pc];self.steps+=1;self.pc+=4
        op=ins&127;rd=ins>>7&31;f=ins>>12&7;rs1=ins>>15&31;rs2=ins>>20&31;f7=ins>>25;r=self.r;a=r[rs1];b=r[rs2];v=None
        if op==0x37:v=sx(ins&0xfffff000,32)
        elif op==0x17:v=pc+sx(ins&0xfffff000,32)
        elif op==0x13:
            imm=sx(ins>>20,12)
            if f==0:v=a+imm
            elif f==1:v=a<<(ins>>20&63)
            elif f==5:v=a>>(ins>>20&63)
            elif f==4:v=a^(imm&MASK)
            elif f==7:v=a&(imm&MASK)
            else:raise AssertionError(('opimm',hex(pc),hex(ins)))
        elif op==0x1b:
            assert f==0;v=sx((a+sx(ins>>20,12))&0xffffffff,32)
        elif op==0x33:
            if f==0:v=a*b if f7==1 else a-b if f7==32 else a+b
            elif f==4:assert f7==0;v=a^b
            elif f==7:assert f7==1;v=a%b if b else a
            elif f==3:v=int(a<b)
            else:raise AssertionError(('op',hex(pc),hex(ins)))
        elif op==3:
            n={3:8,6:4}[f];v=self.load((a+sx(ins>>20,12))&MASK,n);self.loads+=1
        elif op==0x23:
            n={2:4,3:8}[f];imm=sx(((ins>>25)<<5)|(ins>>7&31),12);self.store((a+imm)&MASK,n,b);self.stores+=1
        elif op==0x63:
            imm=sx(((ins>>31)<<12)|((ins>>7&1)<<11)|((ins>>25&63)<<5)|((ins>>8&15)<<1),13)
            yes={0:a==b,1:a!=b,6:a<b,7:a>=b}[f]
            if yes:self.pc=pc+imm
        elif op==0x6f:
            imm=sx(((ins>>31)<<20)|(ins&0xff000)|((ins>>20&1)<<11)|((ins>>21&1023)<<1),21);v=pc+4;self.pc=pc+imm
        elif op==0x67:v=pc+4;self.pc=(a+sx(ins>>20,12))&~1
        elif ins==0xb400007b:self.marks.append(dict(code=r[10],clock_ns=self.clock_ns,pc=pc,loads=self.loads,stores=self.stores))
        elif ins==0x0e00007b:self.clock_ns+=self.rpns_step;self.r[10]=self.clock_ns
        elif ins==0x73:self.exit=True
        else:raise AssertionError(('unsupported',hex(pc),hex(ins)))
        if v is not None and rd:r[rd]=v&MASK
        r[0]=0
    def until(self,pred,limit=6000000):
        end=self.steps+limit
        while not pred():
            assert self.steps<end,('step limit',self.steps,hex(self.pc));self.step()
def expected(seed):
    x=list(range(65536))
    for j in range(65535,0,-1):
        seed=(seed^(seed<<13))&MASK;seed^=seed>>7;seed=(seed^(seed<<17))&MASK
        k=seed%(j+1);x[j],x[k]=x[k],x[j]
    return x
