"""Check that the main mapped pointer guest changed only its node base load."""
from hashlib import sha256
from pathlib import Path
import re

ADDR_LINE=re.compile(r"^\s*([0-9a-f]+):\s+([0-9a-f]{8})\s+")
LOAD=re.compile(r"^\s*LOAD\s+0x[0-9a-f]+\s+(0x[0-9a-f]+)\s+0x[0-9a-f]+\s+(0x[0-9a-f]+)\s+(0x[0-9a-f]+)")
VA=0x60000000

def insns(name):
    return {int(m[1],16):m[2] for s in Path(name).read_text().splitlines() if (m:=ADDR_LINE.match(s))}
def loads(name):
    return [tuple(int(s,16) for s in m.groups()) for s in Path(name).read_text().splitlines() if (m:=LOAD.match(s))]

def main():
    names=("guest-original-objdump.txt","guest-mapped-objdump.txt")
    a,b=map(insns,names)
    assert a.keys()==b.keys()
    edits=[(k,a[k],b[k]) for k in a if a[k]!=b[k]]
    assert len(edits)==2 and edits[1][0]==edits[0][0]+4
    assert edits[0][2]=="600004b7" and edits[1][2]=="00000013",edits
    olds,news=(loads(f"guest-{kind}-readelf.txt") for kind in ("original","mapped"))
    assert olds==news and len(news)==2
    assert all(start+size<=VA or VA+4*1024**2<=start for start,_,size in news)
    text="".join(f"{pc:#x},{old},{new}\n" for pc,old,new in edits)
    Path("guest_instruction_diff.csv").write_text("pc,stock_word,mapped_word\n"+text)
    print(f"Changed words: {len(edits)}; unchanged instructions: {len(a)-len(edits)}; LOAD ranges identical.")
    print(f"Mapped ELF sha256: {sha256(Path('guest-mapped.elf').read_bytes()).hexdigest()}")

if __name__=="__main__":
    main()
