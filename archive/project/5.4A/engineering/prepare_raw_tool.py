#!/usr/bin/env python3
"""One-time source adaptation; only writes this new engineering directory."""
from pathlib import Path
import hashlib

here=Path(__file__).resolve().parent
old=here.parent.parent/"5.3B/engineering/raw_proof.py"
original=old.read_bytes()
assert hashlib.sha256(original).hexdigest()=="77e5d75c44726e0429e17e1fdbf3145718d3650bdc5b7c3eccc518340421c3c2"
text=original.decode()
text=text[:text.index("def expected_chain():")]+text[text.index("def main():"):]
text=text.replace("--jobs 2 --copy-chains","--jobs 2")
text=text.replace('python3 engineering/raw_proof.py --verify-chains          # portable chain check\n','')
text=text.replace('OLD=PROJECT/"4.4C"\nSEED=0x69da093c113d3b59\n','')
text=text.replace('PROJECT=BATCH.parent\n','PROJECT=BATCH.parent\nSOURCE_BATCH_NAME="5.4A"\n')
text=text.replace('    ap.add_argument("--copy-chains",action="store_true")\n','')
text=text.replace('    ap.add_argument("--verify-chains",action="store_true")\n','')
text=text.replace('    if args.verify_chains:\n        print(json.dumps(verify_chains(),indent=2));return\n','')
text=text.replace('    chains=copy_chains() if args.copy_chains else {}\n','    launch_rows=launch_proof(results)\n')
text=text.replace('script_sha256=stream_hash(Path(__file__))[1],**chains)',
                  'script_sha256=stream_hash(Path(__file__))[1],launch_rows=launch_rows)')
text=text.replace('PROCESS_FIELDS=("case","attempt","kind","exit","archive","run","raw_files","supplemental_files",',
    'PROCESS_FIELDS=("case","attempt","kind","exit","archive","evidence_scope","config_present","stats_present","run_present","run","raw_files","supplemental_files",')
text=text.replace('    if not stats:fail("no registered original stats")',
    '    if not stats and receipt.get("exit")==0:fail("successful process has no registered original stats")')
text=text.replace('    if not config_row:fail("no registered config.ini")',
    '    if not config_row and receipt.get("exit")==0:fail("successful process has no registered config.ini")\n'
    '    run_present=any(Path(r["path"]).name=="run.json" for r in files)\n'
    '    if not run_present and receipt.get("exit")==0:fail("successful process has no registered run.json")')
text=text.replace('        archive=receipt.get("archive",""),run=run.relative_to(BATCH).as_posix(),raw_files=len(raw_rows),',
    '        archive=receipt.get("archive",""),evidence_scope="successful_simulation" if receipt.get("exit")==0 else "nonzero_exit_originals",\n'
    '        config_present=int(bool(config_row)),stats_present=int(bool(stats)),run_present=int(run_present),\n'
    '        run=run.relative_to(BATCH).as_posix(),raw_files=len(raw_rows),')
addition=r'''
def launch_proof(processes):
    """Independent triangulation of launcher original, argv, cwd and receipt."""
    fields=("case","attempt","kind","exit","public_run","actual_cwd","actual_outdir",
        "binary","python_config","started","ended","command_sha256","launch_sha256",
        "receipt_sha256","same_argv","same_cwd","isolated_linux_run","launch_errors")
    rows=[]
    for process in processes:
        run=BATCH/process["run"]
        try:
            launch=load(run/"launch.json");status=load(run/"status.json");receipt=load(run/"receipt.json")
            argv=launch["argv"];cwd=launch["cwd"]
            outdirs=[arg.split("=",1)[1] for arg in argv if arg.startswith("--outdir=")]
            if len(outdirs)!=1:raise AssertionError("expected exactly one actual --outdir")
            outdir=outdirs[0]
            isolated=(cwd.endswith("/"+SOURCE_BATCH_NAME+"/runs/"+process["case"]+"/"+process["attempt"]) and
                      cwd.startswith(str(__import__("pathlib").Path('build-work').resolve())+"/") and "/../" not in cwd)
            same_argv=argv==receipt["argv"]==status["argv"]
            same_cwd=cwd==receipt["cwd"]==status["cwd"]==outdir
            issues=int(not isolated)+int(not same_argv)+int(not same_cwd)
            rows.append(dict(case=process["case"],attempt=process["attempt"],kind=process["kind"],
                exit=status.get("exit",""),public_run=process["run"],actual_cwd=cwd,actual_outdir=outdir,
                binary=argv[0],python_config=argv[2],started=launch["started"],ended=status.get("ended",""),
                command_sha256=stream_hash(run/"command.txt")[1],launch_sha256=stream_hash(run/"launch.json")[1],
                receipt_sha256=stream_hash(run/"receipt.json")[1],same_argv=int(same_argv),same_cwd=int(same_cwd),
                isolated_linux_run=int(isolated),launch_errors=issues))
        except Exception as exc:
            row=dict.fromkeys(fields,"");row.update(case=process["case"],attempt=process["attempt"],
                public_run=process["run"],launch_errors=repr(exc));rows.append(row)
    table(HERE/"launch_proof.csv",rows,fields)
    if any(row["launch_errors"]!=0 for row in rows):raise AssertionError("launch proof mismatch; inspect launch_proof.csv")
    return len(rows)

'''
text=text.replace("def main():",addition+"def main():",1)
target=here/"raw_proof.py"
if target.exists():
    assert target.read_text()==text,"refusing to replace a different raw proof tool"
else:target.write_text(text,encoding="utf-8")
(here/"raw_tool_origin.txt").write_text("Copied/adapted only this project's self-authored independent auditor.\n"
    +"source="+str(old)+"\nsource_sha256="+hashlib.sha256(original).hexdigest()+"\n"
    +"result_sha256="+hashlib.sha256(text.encode()).hexdigest()+"\n",encoding="utf-8")
print(target)
