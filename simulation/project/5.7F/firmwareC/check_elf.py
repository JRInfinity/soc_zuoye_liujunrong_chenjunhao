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
def main():
    started=time.time();manifest=json.loads((HERE/'manifest.json').read_text());registry=json.loads((HERE/'seed_registry.json').read_text())
    seeds={k:int(v,16) for k,v in registry['seeds'].items()};assert len(set(seeds.values()))==3
    assert not set(seeds[k] for k in ('i','j'))&set(int(v,16) for v in registry['prior_a_h'])
    machines={};results=[];orders=[];test=[]
    for seed,name in [('i','I0'),('j','J0'),('e','V2')]:
        data,code,syms=elf(name);m=Machine(code);m.until(lambda:len(m.marks)==1);assert m.pc==0x101dc and m.marks[0]['code']==0
        order=expected(seeds[seed]);raw=b''.join(struct.pack('<I',n) for n in order)
        observed=[];p=m.r[19]
        for _ in range(65536):
            assert 0x60000000<=p<0x60400000 and p%64==0;observed.append((p-0x60000000)//64);p=m.load(p,8)
        assert p==m.r[19] and len(set(observed))==65536 and observed==order and m.r[5]==m.r[19]
        (HERE/('order_'+seed+'.u32le')).write_bytes(raw)
        (HERE/('first256_'+seed+'.u32le')).write_bytes(raw[:1024])
        orders.append(dict(seed=seed,seed_hex=hex(seeds[seed]),emulated_elf=name,steps=m.steps,unique_nodes=65536,ring_closure=1,first_node=order[0],order_sha256=sha(raw),first256_sha256=sha(raw[:1024]),match=1))
        machines[seed]=m
    for row in manifest:
        name=row['name'];data,code,syms=elf(name);assert len(data)==row['bytes'] and sha(data)==row['sha256'];assert sha((HERE/(name+'.S')).read_bytes())==row['source_sha256']
        # Prefix includes the exact immediate-generating machine code, not source-only seed text.
        reference={'i':'I0','j':'J0','e':'V2'}[row['seed']]
        assert data[0xe8:0x1dc]==(HERE/reference).read_bytes()[0xe8:0x1dc]
        if row['kind']=='chase':
            pc=syms['chase'];ops=row['extra_ops'];body=[code[pc+4*i] for i in range(3+ops)]
            want=[0x0002b283]+[0x005cccb3,0x03ac8cb3,0x007c8c93,0x013cccb3]*(ops//4)+[0xfff30313]
            assert body[:-1]==want and body[-1]&127==0x63
            # Execute 100 actual dependent steps after copying only the initialized memory/state.
            m=Machine(code);ref=machines[row['seed']];m.mem=[(a,bytearray(b)) for a,b in ref.mem];m.r=ref.r.copy();m.pc=0x101dc
            n=0
            while n<100:
                if m.pc==pc:n+=1
                m.step()
            assert m.r[5]==0x60000000+64*expected(seeds[row['seed']])[100]
            test.append(dict(name=name,test='chase_loop_machinecode',count=100,passed=1,detail='one dependent load and exact effective integer-op count'))
        elif row['kind']=='stream':
            m=Machine(code);ref=machines['e'];m.mem=[(a,bytearray(b)) for a,b in ref.mem];m.r=ref.r.copy();m.pc=0x101dc
            seq=[];head=syms['stream_line']
            while len(seq)<65537:
                if m.pc==head:
                    seq.append((m.r[12]-0x60000000)//64)
                    if len(seq)==65537:break
                m.step()
            assert seq[-1]==seq[0]==0 and len(set(seq[:-1]))==65536
            assert m.loads==m.stores==65536*8
            raw=struct.pack('<65536I',*seq[:-1]);(HERE/(name+'_lines.u32le')).write_bytes(raw)
            test.append(dict(name=name,test='stream_full_machinecode_sweep',count=65536,passed=1,detail=sha(raw)))
        else:
            m=Machine(code);ref=machines['e'];m.mem=[(a,bytearray(b)) for a,b in ref.mem];m.r=ref.r.copy();m.pc=0x101dc
            m.until(lambda:m.pc==syms['after_roi'],limit=2000000)
            expected_rows=list(csv.DictReader((HERE/'markers_expected.csv').open()))
            rows=[r for r in expected_rows if r['name']==name]
            assert [r['code'] for r in m.marks]==[int(r['code']) for r in rows]
            assert all(0<=r['clock_ns']-int(e['target_ns'])<m.rpns_step for r,e in zip(m.marks,rows))
            for k,(r,e) in enumerate(zip(m.marks,rows)):
                nxt=m.marks[k+1] if k+1<len(m.marks) else dict(loads=m.loads,stores=m.stores)
                reads=nxt['loads']-r['loads'];writes=nxt['stores']-r['stores']
                assert (reads==writes==0) if e['state']=='compute' else (reads==writes and reads>0)
            test.append(dict(name=name,test='dynamic_machinecode_synthetic_RPNS',count=len(rows),passed=1,detail='target/state/count pass; synthetic clock is functional only, not gem5 timing'))
        results.append(dict(name=name,kind=row['kind'],elf_bytes=len(data),elf_sha256=sha(data),source_sha256=row['source_sha256'],status='PASS'))
    table(HERE/'order_checks.csv',orders);table(HERE/'functional_checks.csv',test);table(HERE/'elf_checks.csv',results)
    out=dict(status='PASS',elfs=len(results),machinecode_init_seeds=len(orders),tests=len(test),seconds=time.time()-started,scope='RV64IM functional interpreter and structural static checks only; real gem5 timing/address service audited by parent batch')
    (HERE/'check_elf.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out,indent=2))
if __name__=='__main__':main()
