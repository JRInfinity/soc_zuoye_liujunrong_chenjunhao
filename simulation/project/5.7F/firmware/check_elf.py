#!/usr/bin/env python3
"""Read-only static check of all CPU0 ELFs. No simulator or cross-tools needed."""
from pathlib import Path
from hashlib import sha256
from struct import unpack_from, pack
import json

HERE = Path(__file__).resolve().parent
assert __debug__, "run without -O"

def read_elf(row):
    p = HERE / row['name']
    data = p.read_bytes()
    assert row['sha256'] == sha256(data).hexdigest()
    assert row['bytes'] == len(data)
    assert row['source_sha256'] == sha256(p.with_suffix('.S').read_bytes()).hexdigest()
    assert data[:6] == b'\x7fELF\x02\x01'
    assert unpack_from('<H', data, 18)[0] == 243  # RISC-V
    entry, phoff = unpack_from('<QQ', data, 24)
    phsize, count = unpack_from('<HH', data, 54)
    loads = []
    for i in range(count):
        typ, flags, off, va, pa, flen, mlen, align = unpack_from('<II6Q', data, phoff+i*phsize)
        if typ == 1:
            assert pa == va and off % align == va % align
            loads.append((flags, off, va, flen, mlen))
    assert entry == 0x100e8 and len(loads) == 2
    assert loads[1] == (6, 0x200, 0x11200, 0, 0x440000)
    flags, off, va, flen, mlen = loads[0]
    assert (flags,off,va) == (5,0,0x10000) and flen == mlen and flen <= 0x1000
    common = data[entry-va:0x101dc-va]
    assert sha256(common).hexdigest() == row['common_code_sha256']
    assert unpack_from('<4I',common) == (0x00401417,0x11840413,0x600004b7,0x13)
    assert entry+0x401000+0x118 == 0x411200
    assert unpack_from('<I',common,len(common)-4)[0] == 0xb400007b
    return common, {a:unpack_from('<I',data,a-va)[0] for a in range(0x101dc,va+flen,4)}

def sign(n, bits):
    return n - ((n >> (bits-1)) << bits)

def branch(pc, inst):
    assert (inst & 127) == 0x63
    imm = ((inst>>31)<<12) | (((inst>>7)&1)<<11) | (((inst>>25)&63)<<5) | (((inst>>8)&15)<<1)
    return pc + sign(imm,13)

def jump(pc, inst):
    assert (inst & 127) == 0x6f
    imm = ((inst>>31)<<20) | (inst & 0xff000) | (((inst>>20)&1)<<11) | (((inst>>21)&1023)<<1)
    return pc + sign(imm,21)

def check_body(name, code):
    def seq(start, expected):
        assert [code[start+4*i] for i in range(len(expected))] == list(expected), (name,hex(start))
    if name in ('CHASE','LIGHT','HEAVY'):
        extra = {'CHASE':0, 'LIGHT':1, 'HEAVY':16}[name]
        if extra:seq(0x101dc,[0x02500c93,0x00300d13])
        head = 0x101e8 if extra else 0x101e0
        seq(head-4,[0x00200337,0x0002b283]+[0x005cccb3,0x03ac8cb3,0x007c8c93,0x013cccb3]*extra+[0xfff30313])
        bne = head+8+extra*16
        assert code[bne] & 0x01fff07f == 0x31063 and branch(bne,code[bne]) == head
        return dict(chase_ops=3+4*extra, load_pc=hex(head), add_ops=4*extra)
    seq(0x101dc,[0x00048613,0x004003b7,0x00748a33])
    head = 0x101e8 if name == 'STREAM' else 0x103ac
    for i in range(8):
        offset = 8*i
        ld = (offset<<20) | 0x63283
        sd = ((offset>>5)<<25) | ((offset&31)<<7) | 0x563023
        seq(head+i*12,[ld,0x00128293,sd])
    seq(head+96,[0x04060613,0x01466463,0x00048613])
    assert branch(head+100,code[head+100]) == head+108
    detail = dict(stride_bytes=8, updates_per_line=8, line_head=hex(head), sweep_bytes=4194304)
    if name == 'STREAM':
        assert jump(head+108,code[head+108]) == head
    else:
        assert name == 'PHASE'
        for address, value in ((0x101e8,30000000),(0x101f0,500000),(0x10208,8000)):
            assert (code[address] & 127) == 0x37 and (code[address+4] & 127) == 0x1b
            assert (code[address] & 0xfffff000)+sign(code[address+4]>>20,12) == value
        seq(0x101f8,[0x00000b93,0x02500c93,0x00300d13,0x05000d93])
        for pc in (0x10210,0x102e0):
            seq(pc,[0x03ac8cb3,0x007c8c93,0x015cccb3]*16+[0x0e00007b])
            assert branch(pc+196,code[pc+196]) == pc
        assert branch(0x102d8,code[0x102d8]) == 0x1043c
        assert code[0x10418] == 0x0e00007b and branch(0x1041c,code[0x1041c]) == head
        assert jump(0x10420,code[0x10420]) == 0x102d8
        assert all(jump(call,code[call]) == 0x10424 for call in (0x102dc,0x103a8))
        seq(0x10424,[0x018b8533,0x00000593,0xb400007b,0x016a8ab3,0x001b8b93,0x00008067,0x0000006f])
        detail.update(epoch_ns=30000000,phase_ns=500000,markers=80,mul_per_compute_chunk=16)
    return detail

def check_sequence():
    seed=0x69da093c113d3b59
    nodes=list(range(65536))
    for j in range(len(nodes)-1,0,-1):
        seed = (seed ^ (seed<<13)) % (1<<64)
        seed ^= seed >> 7
        seed = (seed ^ (seed<<17)) % (1<<64)
        k = seed%(j+1)
        nodes[j],nodes[k] = nodes[k],nodes[j]
    chain = dict(zip(nodes,nodes[1:]+nodes[:1]))
    cursor=nodes[0]
    for node in nodes:
        assert cursor == node
        cursor=chain[cursor]
    assert cursor == nodes[0] == 34449 and len(chain) == 65536
    expected = sha256(pack('<65536I',*nodes)).hexdigest()
    assert expected == '51b4017fd60bd48eff2a97bf3b6d01b27d9dc47bbe377a47532729fd2296afd8'
    return expected

def main():
    rows=json.loads((HERE/'manifest.json').read_text())
    assert [r['name'] for r in rows] == ['CHASE','LIGHT','HEAVY','STREAM','PHASE']
    result={'check':'static ELF and logical order only','expected_order_sha256':check_sequence()}
    shared=[]
    for row in rows:
        code, body = read_elf(row)
        shared.append(code)
        result[row['name']]=check_body(row['name'],body)
    assert len(set(shared))==1 and len(shared[0])==244
    result.update(common_bytes=len(shared[0]),status='PASS')
    print(json.dumps(result,indent=2))

if __name__=='__main__':main()
