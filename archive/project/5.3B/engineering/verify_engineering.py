#!/usr/bin/env python3
"""SOC53B independent engineering audit. No gem5 import or launches.

python3 engineering/verify_engineering.py historical
python3 engineering/verify_engineering.py design
python3 engineering/verify_engineering.py run RUN_DIRECTORY
python3 engineering/verify_engineering.py batch
All outputs stay in this script's engineering directory.
"""
from __future__ import annotations
import argparse
from collections import Counter
import configparser
import csv
import hashlib
import json
import re
import struct
from pathlib import Path

HERE=Path(__file__).resolve().parent
BATCH=HERE.parent
PROJECT=BATCH.parent
C44=PROJECT/"4.4C"
B44=PROJECT/"4.4B"
OLD=PROJECT/"5.1-5.2"
SEED=0x69da093c113d3b59
PAGE=4096
NODE_VA=0x60000000
NODE_COUNT=65536
CPU_PAGES=1024
POOL_PAGES=20480
NPU_POOL_PAGES=2048
LAYOUTS=("B064_064","B128_128","B256_256","B384_384","B512_512",
         "B1024_000","B768_256","B256_768","B000_1024")


def sha(data):return hashlib.sha256(data).hexdigest()
def file_sha(path):return sha(path.read_bytes())
def load(path):return json.loads(path.read_text())
def config(path):
    c=configparser.ConfigParser(interpolation=None,strict=False);c.optionxform=str
    c.read(path,encoding="utf-8");return c
def csv_rows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def write(path,rows,fields=None):
    rows=list(rows);path.parent.mkdir(parents=True,exist_ok=True)
    fields=fields or list(rows[0])
    with path.open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fields,lineterminator="\n");w.writeheader();w.writerows(rows)
def digest_pages(pages):return sha(struct.pack("<"+"Q"*len(pages),*pages))


def decode(pa):
    """Independent bit decode of actual single-channel RoRaBaCoCh geometry."""
    return pa>>17,(pa>>16)&1,(pa>>13)&7,pa&8191
def encode(row,rank,bank,offset):return (row<<17)|(rank<<16)|(bank<<13)|offset
def row_up(pa):return (pa+131071)//131072


def quotas(layout):
    assert layout in LAYOUTS,layout
    a,b=map(int,layout[1:].split("_"));rest=1024-a-b;q,r=divmod(rest,6)
    return [a,b]+[q+int(k<r) for k in range(6)]


def bank_sequence(layout):
    """Independent deficit-credit formulation; never import experiment builder."""
    q=quotas(layout);odd=[i for i,v in enumerate(q) if v&1]
    pair_quotas=[v//2 for v in q]+[len(odd)//2]
    remaining=pair_quotas.copy();credit=[0]*9;result=[];odd_index=0
    for _ in range(512):
        credit=[x+y for x,y in zip(credit,pair_quotas)]
        selected=max((i for i in range(9) if remaining[i]),key=lambda i:(credit[i],-i))
        remaining[selected]-=1;credit[selected]-=512
        if selected<8:result.extend([selected,selected])
        else:result.extend(odd[odd_index:odd_index+2]);odd_index+=2
    assert len(result)==1024 and [result.count(i) for i in range(8)]==q
    return result


def expected_pages(layout,base):
    assert base%PAGE==0
    npu_row=row_up(base);cpu_row=row_up(base+NPU_POOL_PAGES*PAGE)
    n0=[encode(npu_row+j,0,0,0) for j in range(17)]
    n1=[encode(npu_row+17+j,0,1,PAGE) for j in range(17)]
    cpu=[encode(cpu_row+i//2,0,b,PAGE*(i%2)) for i,b in enumerate(bank_sequence(layout))]
    return n0,n1,cpu


def independent_chain(seed):
    order=list(range(NODE_COUNT));state=seed;mask=(1<<64)-1
    for j in range(NODE_COUNT-1,0,-1):
        state^=(state<<13)&mask;state^=state>>7;state^=(state<<17)&mask
        target=state%(j+1);order[j],order[target]=order[target],order[j]
    return struct.pack("<65536I",*order)


class ELF:
    def __init__(self,path):
        self.path=path;self.data=path.read_bytes();d=self.data
        assert d[:6]==b"\x7fELF\x02\x01",path
        assert struct.unpack_from("<H",d,18)[0]==243,"not RISC-V"
        shoff=struct.unpack_from("<Q",d,40)[0]
        shentsize,shnum=struct.unpack_from("<HH",d,58)
        self.sections=[struct.unpack_from("<IIQQQQIIQQ",d,shoff+i*shentsize) for i in range(shnum)]
        self.symbols={}
        for section in self.sections:
            if section[1]!=2:continue
            strings=self.sections[section[6]];names=d[strings[4]:strings[4]+strings[5]]
            for offset in range(section[4],section[4]+section[5],section[9]):
                name,info,other,shndx,value,size=struct.unpack_from("<IBBHQQ",d,offset)
                label=names[name:names.find(b"\0",name)].decode()
                if label:self.symbols[label]=value
        phoff=struct.unpack_from("<Q",d,32)[0];phentsize,phnum=struct.unpack_from("<HH",d,54)
        self.loads=[]
        for i in range(phnum):
            kind,flags,offset,va,pa,filesize,memsize,align=struct.unpack_from("<IIQQQQQQ",d,phoff+i*phentsize)
            if kind==1:self.loads.append(dict(va=va,offset=offset,filesize=filesize,memsize=memsize,flags=flags))
    def read(self,va,size):
        for x in self.loads:
            if x["va"]<=va and va+size<=x["va"]+x["filesize"]:
                offset=x["offset"]+va-x["va"];return self.data[offset:offset+size]
        raise ValueError((self.path,hex(va),size))
    def executable(self):
        # Executable sections exclude ELF headers (which change with symbol
        # file-name lengths although they are inside the executable LOAD).
        return [(x[3],self.data[x[4]:x[4]+x[5]]) for x in self.sections if x[1]==1 and x[2]&4]


def sign(value,bits):return value-(1<<bits) if value&(1<<(bits-1)) else value
def initial_address(elf,pc,rd):
    a,b=struct.unpack("<II",elf.read(pc,8))
    assert (a>>7)&31==rd
    if a&127==0x17:
        assert b&0x707f==0x13 and (b>>7)&31==rd and (b>>15)&31==rd
        return pc+sign(a&0xfffff000,32)+sign(b>>20,12)
    assert a&127==0x37 and b==0x13
    return sign(a&0xfffff000,32)


def historical():
    out=HERE/"historical";expected=independent_chain(SEED);records=[];prefixes=[];provenance=[]
    for variant,case,filename in (("O","seed-e75O-cpu-only","observed-chain.u32le"),
        ("S","seed-e75SDn-cpu-only","cpu0-ring.bin"),("H","seed-e75HDn-cpu-only","cpu0-ring.bin")):
        run=C44/"runs"/case/"attempt-01";actual=(run/filename).read_bytes();receipt=load(run/"receipt.json")
        assert receipt["exit"]==0 and len(actual)==262144 and actual==expected
        values=struct.unpack("<65536I",actual);assert len(set(values))==65536
        main_variant="O" if variant=="O" else "SH"
        main=ELF(C44/"seeds/e"/f"pointer-{main_variant}.elf")
        probe=ELF(C44/"seeds/e"/f"probe-{main_variant}.elf")
        stop=main.symbols["warmup"]-8
        start=main.symbols["_start"];length=stop-start
        # Probe additions can relocate BSS. Check true symbolic address loads,
        # then byte-compare all subsequent shuffle and linked-cycle creation.
        assert initial_address(main,start,8)==main.symbols["order"]
        assert initial_address(probe,start,8)==probe.symbols["order"]
        main_nodes=main.symbols["nodes"] if variant=="O" else NODE_VA
        probe_nodes=probe.symbols["nodes"] if variant=="O" else NODE_VA
        assert initial_address(main,start+8,9)==main_nodes
        assert initial_address(probe,start+8,9)==probe_nodes
        assert length>16 and main.read(start+16,length-16)==probe.read(start+16,length-16),(variant,"builder body changed")
        current=OLD/"inputs"/f"pointer-{main_variant}"
        assert main.data==current.read_bytes()
        if variant=="O":
            log=(run/"simulation.log").read_text();assert "code=0 cause=exiting with last active thread context" in log
            closure="probe branch returned exit0"
        else:
            info=load(run/"run.json")
            assert len(info["workbegin_ticks"])==4 and info["mapping_probe"]=="chain"
            closure="probe closure check passed before workbegin"
        records.append(dict(seed="e",variant=variant,case=case,run=run.relative_to(PROJECT).as_posix(),
            observed=filename,bytes=len(actual),nodes=65536,unique_nodes=len(set(values)),first_index=values[0],last_index=values[-1],
            full_sha256=sha(actual),first256_sha256=sha(actual[:1024]),independent_shuffle_match=1,
            closure_evidence=closure,main_elf_sha256=sha(main.data),probe_elf_sha256=sha(probe.data),
            same_elf=0,main_nodes_va=hex(main_nodes),probe_nodes_va=hex(probe_nodes),
            main_order_va=hex(main.symbols["order"]),probe_order_va=hex(probe.symbols["order"]),
            shared_builder_bytes=length-16,shared_builder_sha256=sha(main.read(start+16,length-16)),
            current_main_exact=1))
        prefixes.append(dict(variant=variant,start=hex(start+16),end_exclusive=hex(stop),bytes=length-16,address_loads_semantic_match=1,
            source_main=f"{C44.name}/seeds/e/pointer-{main_variant}.S",source_probe=f"{C44.name}/seeds/e/probe-{main_variant}.S",match=1))
        for path in (run/filename,run/"receipt.json",run/"command.txt",run/"simulation.log",main.path,probe.path,current):
            provenance.append(dict(path=path.relative_to(PROJECT).as_posix(),bytes=path.stat().st_size,sha256=file_sha(path)))
    # O and relocated SH must retain all instructions except the node-base pair.
    a,b=(ELF(C44/"seeds/e"/f"pointer-{v}.elf") for v in ("O","SH"))
    aa,bb=a.executable(),b.executable();assert len(aa)==len(bb)==1 and aa[0][0]==bb[0][0] and len(aa[0][1])==len(bb[0][1])
    changes=[]
    for k in range(0,len(aa[0][1]),4):
        x,y=aa[0][1][k:k+4],bb[0][1][k:k+4]
        if x!=y:changes.append(dict(pc=hex(aa[0][0]+k),original_word=x.hex(),relocated_word=y.hex()))
    assert len(changes)==2
    # little endian machine words: lui s1,0x60000 ; nop
    assert [r["relocated_word"] for r in changes]==["b7040060","13000000"],changes
    write(out/"historical_chains.csv",records);write(out/"shared_prefix.csv",prefixes)
    write(out/"relocation_words.csv",changes);write(out/"provenance.csv",provenance)
    (out/"independent-chain.u32le").write_bytes(expected)
    return dict(historical_pass=True,full_actual_chains=3,nodes_each=65536,main_not_probe=True,
        expected_sha256=sha(expected),first256_sha256=sha(expected[:1024]),output=str(out))


def design():
    base=69632;out=HERE/"design";records=[];pages=[]
    originals={name:load(OLD/"runs"/f"e75{name}-cpu-only/attempt-01/mapping.json") for name in ("SDn","HDn")}
    for layout in LAYOUTS:
        n0,n1,cpu=expected_pages(layout,base)
        assert len(set(n0+n1+cpu))==1058
        old=originals["HDn" if layout=="B1024_000" else "SDn"]
        assert all(decode(a)[::3]==decode(b)[::3] and decode(a)[1]==decode(b)[1] for a,b in zip(cpu,old["cpu_pages"]))
        alias={"B128_128":"SDn","B1024_000":"HDn"}.get(layout,"")
        if alias:assert cpu==originals[alias]["cpu_pages"] and [n0,n1]==originals[alias]["npu_pages"]
        records.append(dict(layout=layout,cpu_pages=1024,bank_counts="|".join(map(str,quotas(layout))),
            cpu_map_sha256=digest_pages(cpu),npu0_map_sha256=digest_pages(n0),npu1_map_sha256=digest_pages(n1),
            rank_row_half_preserved=1,old_alias=alias,old_exact=int(bool(alias))))
        for i,pa in enumerate(cpu):
            row,rank,bank,half=decode(pa)
            pages.append(dict(layout=layout,page=i,va=hex(NODE_VA+i*PAGE),pa=hex(pa),rank=rank,bank=bank,row=row,offset=half))
    write(out/"layout_design.csv",records);write(out/"cpu_pages.csv",pages)
    return dict(design_pass=True,layouts=9,cpu_pages_checked=9216,aliases_exact=2,output=str(out))


def resolve_input(value):
    p=Path(value)
    if p.exists():return p
    if "/FinalProject/" in value:
        candidate=PROJECT/value.split("/FinalProject/",1)[1]
        if candidate.exists():return candidate
    # All frozen workload copies are explicitly under this experiment inputs.
    candidate=BATCH/"inputs"/Path(value).name
    if candidate.exists():return candidate
    raise FileNotFoundError(value)


def matrix_outputs(path):
    raw=path.read_bytes();assert len(raw)==768
    vals=struct.unpack("<768b",raw);w=vals[:256];results=[]
    for tile in (0,1):
        x=vals[256*(tile+1):256*(tile+2)]
        y=[sum(int(x[r*16+k])*int(w[k*16+c]) for k in range(16)) for r in range(16) for c in range(16)]
        results.append(struct.pack("<256i",*y))
    return results


def hardware(cfg):
    assert cfg["system"]["cache_line_size"]=="64" and cfg["system"]["mem_mode"]=="timing"
    assert cfg["system.clk_domain"]["clock"]=="1000"
    for i in range(4):
        assert cfg[f"system.cpu{i}"]["type"]=="BaseO3CPU"
        assert cfg[f"system.cpu{i}.dcache"]["size"]=="65536"
        assert cfg[f"system.cpu{i}.icache"]["size"]=="16384"
    assert cfg["system.l2cache"]["size"]=="262144"
    assert cfg["system.mem_ctrl.dram"]["addr_mapping"]=="RoRaBaCoCh"
    dram=cfg["system.mem_ctrl.dram"]
    assert dram["ranks_per_channel"]=="2" and dram["banks_per_rank"]=="8"
    assert int(dram["device_rowbuffer_size"])*int(dram["devices_per_rank"])==8192
    assert cfg["system.dma_budget"]["real_time"]=="true"
    assert cfg["system.dma_budget"]["dynamic"]=="false"
    for i in (0,1):
        n=cfg[f"system.npu{i}"]
        assert [n[k] for k in ("compute_cycles","output_ring_tiles","reserved_pages","max_in_flight")]==["256","64","17","8"]
        s=cfg[f"system.stream{i}"]
        assert [s[k] for k in ("width","height","fps","pixel_bytes","buffer_lines")]==["1920","1080","75","3","3"]
    reference=config(OLD/"runs/e75HDn-fixed40/attempt-01/config.ini")
    sections=[s for s in reference.sections() if re.fullmatch(r"system.cpu[0-3](?:\.(?:dcache|icache))?",s)]
    sections += ["system.clk_domain","system.l2cache","system.l2bus","system.membus","system.mem_ctrl","system.mem_ctrl.dram"]
    checked=0
    for section in sections:
        for key,value in reference[section].items():
            assert cfg[section].get(key)==value,(section,key,value,cfg[section].get(key))
            checked+=1
    return checked


REGION=re.compile(r"STREAM_DMA_REGION base=(\d+) bytes=(\d+) name=(\S+)")
ACTIVE=re.compile(r"NPU_DMA_ACTIVE name=(\S+) base=(\d+) pages=([\d,]+)")
def inspect_run(run):
    run=run.resolve();receipt=load(run/"receipt.json");info=load(run/"run.json");mp=load(run/"mapping.json")
    assert receipt["exit"]==0
    layout=mp["layout"];assert layout in LAYOUTS
    actual=[*mp["npu_pages"],mp["cpu_pages"]];expected=expected_pages(layout,mp["pool_base"])
    assert actual==list(expected),(run,"actual map != independent map")
    assert mp["cached"] and mp["cpu_va"]==NODE_VA and mp["pool_pages"]==POOL_PAGES and mp["npu_pool_pages"]==NPU_POOL_PAGES
    assert mp["cpu_map_sha256"]==digest_pages(mp["cpu_pages"])
    allpages=[p for group in actual for p in group]
    assert len(allpages)==len(set(allpages))==1058 and all(p%PAGE==0 for p in allpages)
    assert min(allpages)>=mp["pool_base"] and max(allpages)+PAGE<=mp["pool_base"]+POOL_PAGES*PAGE
    log=(run/"simulation.log").read_text();active={}
    for name,base,pages in ACTIVE.findall(log):
        active[name]=[int(p) for p in pages.split(",") if p]
        assert int(base)==active[name][0]
    for i in (0,1):assert active[f"system.npu{i}"]==mp["npu_pages"][i]
    regions=[]
    for base,size,name in REGION.findall(log):
        base,size=int(base),int(size);regions.append(dict(name=name,base=base,bytes=size))
        assert all(not(base<=p<base+size) for p in allpages),(run,"video alias")
    assert len(regions)==2
    lines=[]
    for npu,npages in enumerate(mp["npu_pages"]):
        addresses=[npages[o//PAGE]+o%PAGE for o in [*range(0,768,64),*[1024*(slot+1)+line*64 for slot in range(64) for line in range(16)]]]
        assert len(addresses)==len(set(addresses))==1036
        assert all(a%64==0 and a//PAGE*PAGE in npages for a in addresses)
        lines.extend(addresses)
    assert len(set(lines))==2072
    traced=Counter()
    for text in log.splitlines():
        if not text.startswith("NPU_REQUEST "):continue
        r=dict(part.split("=",1) for part in text.split()[1:])
        npu=int(r["source"].removeprefix("system.npu"))
        line,tile,slot,addr=(int(r[k]) for k in ("line","tile","slot","addr"))
        if r["kind"]=="weight":logical=64*line
        elif r["kind"]=="input":logical=256*(1+slot)+64*line;assert slot==tile%2
        else:logical=1024*(1+tile%64)+64*line;assert slot==tile%2
        want=mp["npu_pages"][npu][logical//PAGE]+logical%PAGE
        assert addr==want,(run,npu,r,"actual packet address")
        row,rank,bank,off=decode(addr)
        traced[npu,r["kind"],r["event"],rank,bank,row]+=1
    cfg=config(run/"config.ini");checked=hardware(cfg)
    assert info["mapping_layout"]==layout and info["clock_period_ticks"]==1000
    argv=receipt["argv"]
    def arg(flag):return argv[len(argv)-1-argv[::-1].index(flag)+1]
    assert int(cfg["system.dma_budget"]["period_cycles"])==int(arg("--budget-period"))
    assert cfg["system.dma_budget"]["npu_round_robin"]=="false" and cfg["system.dma_budget"]["media_guard_tail"]=="0"
    programs=[]
    for label,flag,old in (("cpu0","--cpu0-binary","pointer-SH"),("cpu2","--binary","pointer-O"),("cpu1and3","--binary-second","blind-A")):
        p=resolve_input(arg(flag));reference=OLD/"inputs"/old
        assert p.read_bytes()==reference.read_bytes(),(label,p,reference)
        elf=ELF(p)
        if label=="cpu0":
            assert all(x["va"]+x["memsize"]<=NODE_VA or x["va"]>=NODE_VA+4*1024**2 for x in elf.loads)
        programs.append(dict(cpu=label,argument=flag,filename=p.name,bytes=p.stat().st_size,sha256=file_sha(p)))
    rings=[]
    for i,flag in ((0,"--input"),(1,"--input-second")):
        path=resolve_input(arg(flag));want=matrix_outputs(path);ring=run/f"ring{i}.bin"
        assert path.read_bytes()==(OLD/"model/input"/("matrices.in.bin" if i==0 else "matrices1.in.bin")).read_bytes()
        if ring.exists():
            raw=ring.read_bytes();assert len(raw)==64*1026
            seen=set()
            for pos in range(0,len(raw),1026):
                slot,tile=raw[pos:pos+2];payload=raw[pos+2:pos+1026]
                assert slot not in seen and 0<=slot<64 and tile==slot%2 and payload==want[tile]
                seen.add(slot)
                rings.append(dict(case=receipt["case"],npu=i,slot=slot,tile=tile,output_sha256=sha(payload),errors=0))
            assert len(seen)==64
        elif info.get("mapping_probe")=="ring":raise AssertionError((run,"missing ring",i))
    out=HERE/"run_audits"/receipt["case"]/run.name
    summary=dict(case=receipt["case"],attempt=run.name,layout=layout,run=run.relative_to(PROJECT).as_posix(),
        config_sha256=file_sha(run/"config.ini"),mapping_sha256=file_sha(run/"mapping.json"),
        cpu_pages=1024,npu_pages=34,dma_lines=2072,video_regions=len(regions),hardware_fields=checked,
        page_decode_match=1,old_alias="SDn" if layout=="B128_128" else "HDn" if layout=="B1024_000" else "",
        ring_slots_verified=len(rings),actual_request_records=sum(traced.values()),actual_active_pages_match=1,cached_mapping=1,pass_engineering=1)
    write(out/"summary.csv",[summary]);write(out/"programs.csv",programs)
    write(out/"rings.csv",rings,("case","npu","slot","tile","output_sha256","errors"))
    write(out/"video_regions.csv",regions)
    write(out/"decoded_requests.csv",(dict(case=receipt["case"],npu=n,kind=kind,event=event,rank=rank,bank=bank,row=row,records=count)
        for (n,kind,event,rank,bank,row),count in sorted(traced.items())),("case","npu","kind","event","rank","bank","row","records"))
    return summary


def source_evidence():
    out=HERE/"source_evidence";out.mkdir(exist_ok=True);rows=[];text=[]
    specs=[(OLD/"model/board/tile_npu.cc",106,156,"reserved one-to-one NPU pages; actual ACTIVE logging"),
        (OLD/"model/board/tile_npu.cc",157,185,"logical address map and W/X physical initialization"),
        (OLD/"model/board/tile_npu.cc",442,470,"signed INT8 MAC and little-endian INT32 block ready"),
        (OLD/"model/board/tile_npu.cc",685,717,"sixteen write responses before complete/release"),
        (OLD/"model/board/tile_npu.cc",729,753,"actual mapped physical output readback and per-slot dump"),
        (OLD/"model/mem/dram_interface.cc",838,879,"native actual DRAM RoRaBaCoCh decoder"),
        (BATCH/"address_layout.py",64,78,"cached process map True and C++ mappedPages assertion")]
    for path,begin,end,purpose in specs:
        source=path.read_text().splitlines()
        text.append(f"SOURCE {path.relative_to(PROJECT).as_posix()} LINES {begin}-{end}\n")
        text.extend(f"{i}: {source[i-1]}\n" for i in range(begin,min(end,len(source))+1))
        rows.append(dict(path=path.relative_to(PROJECT).as_posix(),bytes=path.stat().st_size,sha256=file_sha(path),
            begin_line=begin,end_line=min(end,len(source)),purpose=purpose))
    write(out/"source_support.csv",rows)
    (out/"source_excerpts.txt").write_text("".join(text),encoding="utf-8")
    matrix=[]
    for i,name in enumerate(("matrices.in.bin","matrices1.in.bin")):
        path=OLD/"model/input"/name;outputs=matrix_outputs(path)
        for tile,payload in enumerate(outputs):matrix.append(dict(npu=i,input=name,input_sha256=file_sha(path),tile=tile,output_bytes=len(payload),reference_sha256=sha(payload)))
    write(out/"matrix_reference.csv",matrix)
    return dict(source_evidence=True,snippets=len(specs),matrix_outputs=len(matrix),output=str(out))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("mode",choices=("historical","design","sources","run","batch"));p.add_argument("run",nargs="?",type=Path)
    args=p.parse_args()
    if args.mode=="historical":result=historical()
    elif args.mode=="design":result=design()
    elif args.mode=="sources":result=source_evidence()
    elif args.mode=="run":
        assert args.run is not None;result=inspect_run(args.run)
    else:
        results=[];errors=[]
        for receipt in sorted((BATCH/"runs").glob("*/*/receipt.json")):
            try:
                if load(receipt).get("exit")!=0:continue
                results.append(inspect_run(receipt.parent))
            except Exception as exc:errors.append(dict(run=receipt.parent.relative_to(PROJECT).as_posix(),error=repr(exc)))
        write(HERE/"batch_engineering.csv",results, list(results[0]) if results else ("case",))
        write(HERE/"batch_errors.csv",errors,("run","error"))
        result=dict(runs_checked=len(results),errors=errors)
    print(json.dumps(result,indent=2))
    if result.get("errors"):raise SystemExit(1)


if __name__=="__main__":main()
