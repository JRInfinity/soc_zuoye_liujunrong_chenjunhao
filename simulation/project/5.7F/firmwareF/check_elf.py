#!/usr/bin/env python3
"""Read actual RV64IM ELF machine code and validate semantics, never run gem5.
RPNS is synthetic. These checks establish instruction/data functionality only.
"""
import csv,hashlib,json,struct,time
from pathlib import Path
from rv64_machine import Machine,elf,expected,sha,table
HERE=Path(__file__).resolve().parent

class TraceMachine(Machine):
    def __init__(self,code):
        super().__init__(code);self.pointer_loads=[]
    def load(self,a,n):
        if 0x60000000<=a<0x60400000 and n==8:
            self.pointer_loads.append((a-0x60000000)//64)
        return super().load(a,n)

def clone(code,reference):
    m=TraceMachine(code);m.mem=[(a,bytearray(b)) for a,b in reference.mem]
    m.r=reference.r.copy();m.pc=0x101dc
    return m

def main():
    begun=time.time();manifest=json.loads((HERE/'manifest.json').read_text())
    registry=json.loads((HERE/'seed_registry.json').read_text());seeds={k:int(v,16) for k,v in registry['seeds'].items()}
    assert len(set(seeds.values()))==2 and not set(seeds.values())&{int(v,16) for v in registry['prior']}
    machines={};chains={};orders=[];checks=[];tests=[];marks=[]
    for seed,name in [('k','K20'),('l','L36')]:
        data,code,syms=elf(name);m=Machine(code);m.until(lambda:len(m.marks)==1)
        assert m.pc==0x101dc and m.marks[0]['code']==0 and m.r[5]==m.r[19]
        observed=[];p=m.r[19]
        for i in range(65536):
            assert 0x60000000<=p<0x60400000 and p%64==0
            observed.append((p-0x60000000)//64);p=m.load(p,8)
        want=expected(seeds[seed]);assert p==m.r[19] and len(set(observed))==65536 and observed==want
        raw=struct.pack('<65536I',*observed);(HERE/('order_'+seed+'.u32le')).write_bytes(raw);(HERE/('first256_'+seed+'.u32le')).write_bytes(raw[:1024])
        orders.append(dict(seed=seed,seed_hex=hex(seeds[seed]),emulated_elf=name,main_sha256=sha(data),nodes_va='0x60000000',order_va='0x411200',node_count=65536,node_bytes=64,unique_nodes=len(set(observed)),ring_closure=1,first_node=observed[0],observed_chain_sha256=sha(raw),observed_first256_sha256=sha(raw[:1024]),match=1,steps=m.steps))
        machines[seed]=m;chains[seed]=observed
    expected_rows=list(csv.DictReader((HERE/'markers_expected.csv').open(encoding='utf-8')))
    for row in manifest:
        name=row['name'];data,code,syms=elf(name);refname={'k':'K20','l':'L36'}[row['seed']]
        assert len(data)==row['bytes'] and sha(data)==row['sha256'] and sha((HERE/(name+'.S')).read_bytes())==row['source_sha256']
        assert data[0xe8:0x1dc]==(HERE/refname).read_bytes()[0xe8:0x1dc]
        if row['kind']=='chase':
            pc=syms['chase'];ops=row['extra_ops'];body=[code[pc+4*i] for i in range(3+ops)]
            want=[0x0002b283]+[0x005cccb3,0x03ac8cb3,0x007c8c93,0x013cccb3]*(ops//4)+[0xfff30313]
            assert body[:-1]==want and body[-1]&127==0x63
            m=clone(code,machines[row['seed']]);m.until(lambda:len(m.pointer_loads)>=1024)
            assert m.pointer_loads==chains[row['seed']][:1024]
            assert m.r[5]==0x60000000+64*chains[row['seed']][1024]
            tests.append(dict(name=name,test='dependent_chase_machinecode',count=1024,passed=1,detail=f'one dependent ld plus {ops} effective integer ops per iteration; no stores'))
        elif row['kind']=='stream':
            m=clone(code,machines[row['seed']]);head=syms['stream_line'];seq=[]
            while len(seq)<65537:
                if m.pc==head:
                    seq.append((m.r[12]-0x60000000)//64)
                    if len(seq)==65537:break
                m.step()
            assert seq[-1]==seq[0]==0 and len(set(seq[:-1]))==65536
            assert seq[:-1]==[(5*j)%65536 for j in range(65536)] and m.loads==m.stores==65536*8
            raw=struct.pack('<65536I',*seq[:-1]);(HERE/'V5_lines.u32le').write_bytes(raw)
            tests.append(dict(name=name,test='stream_full_machinecode_sweep',count=65536,passed=1,detail=sha(raw)))
        else:
            pc=syms['chase'];body=[code[pc+4*i] for i in range(37)]
            assert body==[0x0002b283]+[0x005cccb3,0x03ac8cb3,0x007c8c93,0x013cccb3]*9
            m=clone(code,machines[row['seed']]);m.clock_ns=29990000;m.rpns_step=1000
            # Four post-ROI state marks establish that the guest still runs and reads.
            rows=[r for r in expected_rows if r['name']==name]
            m.until(lambda:len(m.marks)>=len(rows)+4,limit=5000000)
            assert not m.exit and len(m.marks)==len(rows)+4
            for idx,event in enumerate(m.marks):
                target=30000000+(0 if idx==0 else row['first_us']*1000+(idx-1)*row['period_us']*1000)
                assert event['code']==9000+idx and 0<=event['clock_ns']-target<m.rpns_step
                following=m.marks[idx+1] if idx+1<len(m.marks) else None
                reads='' if following is None else following['loads']-event['loads']
                writes='' if following is None else following['stores']-event['stores']
                if following is not None:
                    assert writes==0 and (reads==0 if idx%2==0 else reads>0)
                marks.append(dict(name=name,index=idx,code=event['code'],target_ns=target,synthetic_clock_ns=event['clock_ns'],error_ns=event['clock_ns']-target,state='compute' if idx%2==0 else 'chase',loads_to_next_mark=reads,stores_to_next_mark=writes,in_roi=int(target<70000000)))
            n=len(m.pointer_loads)
            assert m.pointer_loads==[chains[row['seed']][i%65536] for i in range(n)]
            assert m.r[5]==0x60000000+64*chains[row['seed']][n%65536]
            assert m.marks[-1]['clock_ns']>70000000 and any(r['target_ns']>=70000000 and r['state']=='chase' and r['loads_to_next_mark'] for r in marks if r['name']==name)
            tests.append(dict(name=name,test='dynamic_chase_synthetic_RPNS',count=len(m.marks),passed=1,detail='absolute targets, markers, no compute memory, continuing pointer cursor, no stores, continued post70ms; synthetic functional time only'))
        checks.append(dict(name=name,kind=row['kind'],elf_bytes=len(data),elf_sha256=sha(data),source_sha256=row['source_sha256'],status='PASS'))
    table(HERE/'order_checks.csv',orders);table(HERE/'functional_checks.csv',tests);table(HERE/'elf_checks.csv',checks);table(HERE/'markers_functional.csv',marks)
    out=dict(status='PASS',elfs=len(checks),machinecode_init_seeds=len(orders),tests=len(tests),seconds=time.time()-begun,scope='Independent RV64IM functional interpreter; actual ELF machine code initializes shuffle and ring. Synthetic RPNS tests are not gem5 timing evidence.')
    (HERE/'check_elf.json').write_text(json.dumps(out,indent=2)+'\n',encoding='utf-8');print(json.dumps(out,indent=2))
if __name__=='__main__':main()
