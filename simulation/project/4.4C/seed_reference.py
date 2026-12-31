
"""Compile and fingerprint the frozen independent RV64 inputs."""
import csv
import difflib
import hashlib
import os
import platform
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

DIR=Path(__file__).resolve().parent
PROJECT=DIR.parent
V41=PROJECT/"4.1"
V42=PROJECT/"4.2D"
LOCAL=Path.home()/DIR.name
ORIGIN=Path((V41/"build_root.txt").read_text().strip())
GEM5=ORIGIN/"sim/gem5.opt"
GEM5_SHA="87bc455378ad8fc17499ac2b6311289adeed1336b307df66c206559dd0c4a09e"
OLD42_SHA="a69b2f02575e8c41ade228b3ca3939bc7af6b18a1f352b305e83bd4064aad9d8"
OLD41_SHA="933968dfa992a29a5143a03887baebd02c768fbb9025761ddfdaa93f13b80791"
T=5.349676061813812
SEEDS={"a":0x69da093c113d3b39,"b":0x69da093c113d3bd3}
EPOCH_PS=25_000_000_000
STEP=100_000_000

def digest(p):
    with p.open("rb") as f:
        h=hashlib.sha256()
        for b in iter(lambda:f.read(8<<20),b""):
            h.update(b)
        return h.hexdigest()

def read_csv(p):
    with p.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))

def write_csv(p, rows, fields=None):
    if fields is None:
        fields=list(dict.fromkeys(k for row in rows for k in row))
    with p.open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=fields,lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

def archived(batch, case):
    return max(p.parent for p in (batch/"runs"/case).glob("*/status.txt") if p.read_text().strip()=="0")

def patch(src, replacements, name):
    before=src.read_text()
    after=before
    for a,b in replacements:
        if after.count(a)!=1:
            raise ValueError((src,a))
        after=after.replace(a,b)
    (DIR/name).write_text(after)
    (DIR/(name+".diff")).write_text("".join(difflib.unified_diff(
        before.splitlines(True),after.splitlines(True),fromfile=src.parent.name+"/"+src.name,tofile=name)))
    return DIR/name

def env_and_tools():
    env=dict(os.environ)
    directory=(Path(__import__("os").environ.get("FINAL_GEM5_WORK", str(Path.home() / "soc-final-build"))) / "binutils/usr")
    env["LD_LIBRARY_PATH"]=str(directory/"lib/x86_64-linux-gnu")
    return env,{k:directory/"bin"/f"riscv64-linux-gnu-{k}" for k in ("as","ld","readelf","objdump")}

def compile_elf(source, result, tool, env, macros=(), obj_name=None):
    result.parent.mkdir(parents=True,exist_ok=True)
    obj=result.with_name(obj_name) if obj_name else result.with_suffix(".o")
    definition=[x for k,v in macros for x in ("--defsym",f"{k}={v}")]
    commands=([tool["as"],"-march=rv64im","-mabi=lp64",*definition,"-o",obj,source],
              [tool["ld"],"-m","elf64lriscv","-static","-o",result,obj])
    with (DIR/"build_commands.txt").open("a") as listing, (DIR/"build.log").open("ab") as log:
        for command in commands:
            listing.write(shlex.join(map(str,command))+"\n")
            subprocess.run(command,check=True,env=env,stdout=log,stderr=subprocess.STDOUT)
    return result

def prepare():
    assert digest(V41/"csv_fingerprints.csv")==OLD41_SHA and digest(V42/"csv_fingerprints.csv")==OLD42_SHA
    assert digest(GEM5)==GEM5_SHA
    prior=archived(V42,"regression-p500-c2")
    prior_files={r["case"]:r for r in read_csv(V42/"all_receipts.csv")}
    for name in ("stats.txt","config.ini","run.json","switches.tsv","system_used.py"):
        assert digest(prior/name)==prior_files["regression-p500-c2"][name.replace(".","_")+"_sha256"]
    assert digest(prior/"system_used.py")==digest(V42/"system_sample.py")
    reference=archived(V41,"p500-c2")
    verified=read_csv(V41/"main_receipts.csv")
    entry=next(r for r in verified if r["case"]=="p500-c2")
    for name in ("stats.txt","config.ini","run.json","switches.tsv"):
        assert digest(reference/name)==entry[name+"_sha256"],name
    local=LOCAL
    local.mkdir(exist_ok=True)
    (DIR/"build_root.txt").write_text(str(local)+"\n")
    (DIR/"preflight.txt").write_text(f"4.1 fingerprint {OLD41_SHA}\n4.2D fingerprint {OLD42_SHA}\n"
                                        f"Frozen simulator {GEM5_SHA}\n"
                                        "Regression raw artifacts checked against both signed receipts\n"+
              subprocess.check_output(["bash","-c","true"],text=True)+
              f"Python {platform.python_version()}\n")
    for src,dest in ((V41/"versions.txt","4.1_versions.txt"),(V41/"build_commands.txt","4.1_build_commands.txt"),
                     (V42/"system_sample.py","system_reference.py"),
                     (V42/"controller.diff","frozen_controller.diff"),
                     (PROJECT/"phase_reversal_stage4a_probe_config.py","probe_config.py")):
        shutil.copyfile(src,DIR/dest)
    config=patch(V42/"system_sample.py",[
        ('    args = parser.parse_args()', '''    parser.add_argument("--blind-first-cpu3-us", type=int, choices=(50, 300))
    args = parser.parse_args()
    if args.blind_first_cpu3_us is not None and args.dynamic_phase_us != 500:
        parser.error("Blind timing requires 500 us steady phases")'''),
        ('            target = args.dynamic_epoch_ns * 1000 + index * args.dynamic_phase_us * 1000000',
         '''            if args.blind_first_cpu3_us is not None and index:
                first_us = args.blind_first_cpu3_us if cpu == 3 else 50
                offset_us = first_us + (index - 1) * args.dynamic_phase_us
            else:
                offset_us = index * args.dynamic_phase_us
            target = args.dynamic_epoch_ns * 1000 + offset_us * 1000000'''),
        ('    (out / "run.json").write_text', '''    if args.blind_first_cpu3_us is not None:
        info["blind_first_cpu3_us"] = args.blind_first_cpu3_us
    (out / "run.json").write_text''')], "system_blind.py")
    assembly=patch(V41/"dynamic.S",[
        ('    li s7, 0                   # phase index (even compute, odd streaming)', '''    li s11, FIRST_CPU1_NS
    li t0, 3
    bne s8, t0, initial_ready
    li s11, FIRST_CPU3_NS
initial_ready:
    li s7, 0                   # phase index (even compute, odd streaming)'''),
        ('    add s5, s5, s6             # no drift from late polls or actual marker time', '''    bnez s7, advance_regular
    add s5, s5, s11            # initial compute fragment
    j advance_done
advance_regular:
    add s5, s5, s6             # steady 500-us spacing without drift
advance_done:''')], "blind_dynamic.S")

    sys.path.insert(0,str(PROJECT))
    from phase_reversal_stage4a_seed import EXPORT, expected_chain, prove_binary, sha
    env,tool=env_and_tools()
    with (DIR/"toolchain.txt").open("w") as f:
        for path in tool.values():
            subprocess.run([path,"--version"],env=env,stdout=f,check=True)
    source=(PROJECT/"pointer_chase.S").read_text()
    original=(ORIGIN/"workload/pointer_chase").read_bytes()
    seeds=[]
    deps=[GEM5,ORIGIN/"workload/phase5000",ORIGIN/"workload/phase500",config,assembly,DIR/"probe_config.py"]
    for tag,seed in SEEDS.items():
        folder=DIR/"seeds"/tag
        folder.mkdir(parents=True,exist_ok=True)
        target=local/"inputs"/tag
        path=folder/"pointer_chase.S"
        old_hex="0x69da093c113d3b7b"
        assert source.count(old_hex)==1
        tagged=source.replace(old_hex,f"0x{seed:016x}")
        path.write_text(tagged)
        (folder/"seed.diff").write_text("".join(difflib.unified_diff(source.splitlines(True),tagged.splitlines(True),
                                                                  fromfile="pointer_chase.S",tofile=f"seed-{tag}/pointer_chase.S")))
        main=compile_elf(path,target/"pointer_chase",tool,env)
        probe_source=folder/"probe.S"
        probe_source.write_text(tagged.replace("    # One warm-up traversal","    j export_chain\n    # One warm-up traversal").replace(
            "    .section .bss",EXPORT+"\n    .section .bss"))
        probe=compile_elf(probe_source,target/"probe",tool,env)
        disassembly=subprocess.check_output([tool["objdump"],"-d","-M","no-aliases",main],env=env,text=True)
        layout=subprocess.check_output([tool["readelf"],"-W","-h","-l","-s",main],env=env,text=True)
        before,after=prove_binary(original,main.read_bytes(),seed,disassembly,layout)
        (folder/"main.objdump.txt").write_text(disassembly)
        (folder/"main.readelf.txt").write_text(layout)
        expected=expected_chain(seed)
        assert len(expected)==65536*4
        (folder/"expected-chain.u32le").write_bytes(expected)
        for elf in (main,probe):
            shutil.copyfile(elf,folder/elf.name)
        deps.extend((main,probe,path,probe_source))
        seeds.append(dict(seed=tag,seed_hex=f"0x{seed:016x}",main_sha256=digest(main),probe_sha256=digest(probe),
                          source_sha256=digest(path),original_instruction=f"{before:08x}",new_instruction=f"{after:08x}",
                          seed_pc="0x10130",nodes_va="0x11200",order_va="0x411200",node_count=65536,node_bytes=64,
                          expected_first256_sha256=sha(expected[:1024]),expected_chain_sha256=sha(expected)))
    assert seeds[0]["expected_chain_sha256"]!=seeds[1]["expected_chain_sha256"]
    for label,first in (("S",50000),("A",300000)):
        program=compile_elf(assembly,local/"inputs"/f"blind-{label}",tool,env,(
            ("EPOCH_NS",25000000),("PHASE_NS",500000),("FIRST_CPU1_NS",50000),("FIRST_CPU3_NS",first)))
        shutil.copyfile(program,DIR/program.name)
        layout=subprocess.check_output([tool["readelf"],"-W","-h","-l","-s",program],env=env,text=True)
        (DIR/f"blind-{label}.readelf.txt").write_text(layout)
        deps.append(program)
    argv=shlex.split((prior/"command.txt").read_text())
    deps.extend(Path(argv[argv.index(flag)+1]) for flag in ("--input","--input-second"))
    write_csv(DIR/"seeds_built.csv",seeds)
    write_csv(DIR/"inputs.csv",[dict(path=str(p),bytes=p.stat().st_size,sha256=digest(p)) for p in deps])
    print(f"Frozen input verification and build complete: {local}",flush=True)

if __name__=="__main__":
    prepare()
