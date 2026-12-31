#!/usr/bin/env python3
"""Static ELF + independent shuffle audit; does not claim guest execution."""
from pathlib import Path
import csv,difflib,hashlib,json,struct
from array import array
from build_firmware import HERE,PROJECT,SEEDS,EARLIER,expected,sha,csvout

class ELF:
    def __init__(self,p):
        self.raw=p.read_bytes();d=self.raw
        assert d[:6]==b'\x7fELF\x02\x01' and struct.unpack_from('<H',d,18)[0]==243
        self.entry=struct.unpack_from('<Q',d,24)[0]
        shoff=struct.unpack_from('<Q',d,40)[0];ss,sn=struct.unpack_from('<HH',d,58)
        sections=[struct.unpack_from('<IIQQQQIIQQ',d,shoff+i*ss) for i in range(sn)];self.symbols={}
        for s in sections:
            if s[1]!=2:continue
            st=sections[s[6]];names=d[st[4]:st[4]+st[5]]
            for o in range(s[4],s[4]+s[5],s[9]):
                name,info,other,idx,value,size=struct.unpack_from('<IBBHQQ',d,o)
                label=names[name:names.find(b'\0',name)].decode()
                if label and (info&15)!=4:self.symbols[label]=value
        ph=struct.unpack_from('<Q',d,32)[0];ps,pn=struct.unpack_from('<HH',d,54);self.loads=[]
        for i in range(pn):
            typ,flags,off,va,pa,fs,ms,align=struct.unpack_from('<IIQQQQQQ',d,ph+i*ps)
            if typ==1:self.loads.append(dict(va=va,offset=off,filesize=fs,memsize=ms,flags=flags))
    def read(self,va,n):
        for s in self.loads:
            if s['va']<=va and va+n<=s['va']+s['filesize']:
                o=s['offset']+va-s['va'];return self.raw[o:o+n]
        raise ValueError((va,n))

def alternate_shuffle(seed):
    # Separate implementation: explicit unsigned register writes after each op.
    v=array('I',range(65536));x=seed;MASK=18446744073709551615
    for size in range(65536,1,-1):
        x=(x^(x<<13))&MASK;x=(x^(x>>7))&MASK;x=(x^(x<<17))&MASK
        j=x%size;last=size-1;tmp=v[last];v[last]=v[j];v[j]=tmp
    return struct.pack('<65536I',*v)
def main():
    rows=[];seeds=[];diffrows=[]
    for seed,value in SEEDS.items():
        data=expected(value);assert data==alternate_shuffle(value)==(HERE/'expected'/(seed+'-chain.u32le')).read_bytes()
        vals=struct.unpack('<65536I',data);assert len(set(vals))==65536
        seeds.append(dict(seed=seed,seed_hex=hex(value),node_count=65536,unique_nodes=65536,first_node=vals[0],
            full_sha256=sha(data),first256_sha256=sha(data[:1024]),different_from_a_f=int(value not in EARLIER),
            independent_shuffles_match=1,actual_execution='pending_coordinator_probe'))
        for kind in ('O','SH','dual'):
            name=seed+'-'+kind;e=ELF(HERE/'bin'/name);ref=ELF(HERE/'bin'/('e-'+kind))
            assert e.entry==ref.entry and e.loads==ref.loads and e.symbols==ref.symbols
            changes=[i for i,(a,b) in enumerate(zip(e.raw,ref.raw)) if a!=b]
            assert len(e.raw)==len(ref.raw)
            if seed=='e':assert not changes
            else:assert len({i//4 for i in changes})==1 and changes
            high=[s for s in e.loads if s['va']<0x60800000 and s['va']+s['memsize']>0x60000000]
            assert not high,'formal main cannot preallocate mapped VA chains'
            if kind=='dual':
                assert struct.unpack('<8Q',e.read(e.symbols['deadline_pairs'],64))==(40000000,60000000,35000000,65000000,45000000,55000000,40370000,60370000)
                assert struct.unpack('<I',e.read(e.symbols['chase'],4))[0]==0x0002b283
                assert e.read(e.symbols['chase']+12,4)==struct.pack('<I',0x0e00007b)
                va='0x60000000|0x60400000';poll=8
            else:va=hex(e.symbols['nodes']) if kind=='O' else '0x60000000';poll=''
            rows.append(dict(name=name,bytes=len(e.raw),sha256=sha(e.raw),entry=hex(e.entry),nodes_va=va,
                order_va=hex(e.symbols['order']),same_symbol_addresses=1,same_load_layout=1,
                differing_bytes=len(changes),changed_offsets='|'.join(map(str,changes)),reads_per_clock_poll=poll,
                no_formal_high_va_loads=1,static_pass=1))
            if seed!='e':
                a=(HERE/'sources'/('e-'+kind+'.S')).read_text();b=(HERE/'sources'/(name+'.S')).read_text()
                assert a.replace(hex(SEEDS['e']),hex(value))==b
                diff=''.join(difflib.unified_diff(a.splitlines(True),b.splitlines(True),fromfile='engineering/sources/e-'+kind+'.S',tofile='engineering/sources/'+name+'.S'))
                p=HERE/'diffs'/(name+'.diff');p.write_text(diff,encoding='utf-8',newline='\n')
                diffrows.append(dict(path=str(p.relative_to(HERE)),bytes=len(diff.encode()),sha256=sha(diff.encode())))
    a=ELF(HERE/'bin/e-dual');b=ELF(HERE/'bin/e-A3')
    assert a.symbols==b.symbols and a.loads==b.loads
    dif=[i for i,(x,y) in enumerate(zip(a.raw,b.raw)) if x!=y]
    assert dif==[629,630]
    # e-A3 retains the same dynamic operations and changes only source register.
    assert a.read(0x10274,4)==struct.pack('<I',0x000b0293)
    assert b.read(0x10274,4)==struct.pack('<I',0x00038293)
    csvout(HERE/'elf_audit.csv',rows);csvout(HERE/'expected_fingerprints.csv',seeds)
    csvout(HERE/'diff_fingerprints.csv',diffrows)
    result=dict(errors=0,formal_elves_checked=len(rows),independent_shuffles=3,A3_same_layout=True,
        A3_changed_instruction='mv t0,s6 -> mv t0,t2',A3_file_offsets=dif,guest_execution_claimed=False)
    (HERE/'static_audit.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))
if __name__=='__main__':main()
