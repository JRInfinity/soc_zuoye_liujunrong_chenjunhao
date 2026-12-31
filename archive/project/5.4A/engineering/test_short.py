#!/usr/bin/env python3
"""Exercise ONLY this engineering directory's readers. Never starts gem5."""
from pathlib import Path
import csv
import hashlib
import json
import subprocess
import sys

HERE=Path(__file__).resolve().parent
BATCH=HERE.parent
CASES=("e75B000_1024-pd-smoke","e75B1024_000-alt-smoke","e75B1024_000-pd-smoke", "e75B512_512-arr-smoke","e75B512_512-prr-smoke")

def main():
    checks=[]
    for case in CASES:
        run=BATCH/"runs"/case/"attempt-02"
        assert json.loads((run/"receipt.json").read_text())["exit"]==0
        log=HERE/(case+"-engineering-test.log")
        with log.open("wb") as f:
            p=subprocess.run([sys.executable,str(HERE/"verify_engineering.py"),"run",str(run)],stdout=f,stderr=subprocess.STDOUT)
        if p.returncode:raise RuntimeError((case,p.returncode,log))
        with (HERE/"run_audits"/case/"attempt-02/summary.csv").open(newline="") as f:r=next(csv.DictReader(f))
        assert int(r["slices_verified"])==10
        checks.append(dict(case=case,attempt="attempt-02",exit=0,engineering_pass=r["pass_engineering"],
            slices=r["slices_verified"],mapping_match=r["same_old_mapping"],hardware_fields=r["hardware_fields"],
            actual_requests=r["actual_request_records"],transport_match=r["source_transport_match"],log=log.name))
    args=[sys.executable,str(HERE/"raw_proof.py"),"--jobs","2"]
    for case in CASES:args.extend(["--case",case])
    with (HERE/"test-raw-attempt-02.log").open("wb") as f:
        p=subprocess.run(args,stdout=f,stderr=subprocess.STDOUT)
    if p.returncode:raise RuntimeError(("raw",p.returncode))
    with (HERE/"raw_proof.csv").open(newline="") as f:proof=list(csv.DictReader(f))
    assert len(proof)==10 and all(r["pass_raw"]=="1" for r in proof)
    assert sum(r["exit"]=="0" for r in proof)==5 and sum(r["exit"]=="2" for r in proof)==5
    assert all(r["config_present"]==r["run_present"]=="0" and r["evidence_scope"]=="nonzero_exit_originals" for r in proof if r["exit"]=="2")
    # A renamed empty root proves the original-file reader needs no old module,
    # old live binary, system configuration or same physical drive letter.
    portable=HERE/"portable-test/renamed-batch"
    (portable/"engineering").mkdir(parents=True,exist_ok=True)
    program=(HERE/"raw_proof.py").read_bytes()
    (portable/"engineering/raw_proof.py").write_bytes(program)
    case="e75B1024_000-alt-smoke"
    for attempt in ("attempt-01","attempt-02"):
        source=BATCH/"runs"/case/attempt
        dest=portable/"runs"/case/attempt
        dest.mkdir(parents=True,exist_ok=True)
        receipt=json.loads((source/"receipt.json").read_text())
        names={r["file"] for r in receipt["raw"]}|{"command.txt","launch.json","status.json","receipt.json","system_used.py"}
        for name in names:
            data=(source/name).read_bytes();target=dest/name
            if target.exists():assert target.read_bytes()==data
            else:target.write_bytes(data)
    with (HERE/"portable-test.log").open("wb") as f:
        p=subprocess.run([sys.executable,str(portable/"engineering/raw_proof.py"),"--jobs","1","--no-cache"],stdout=f,stderr=subprocess.STDOUT)
    if p.returncode:raise RuntimeError(("portable",p.returncode))
    with (portable/"engineering/raw_proof.csv").open(newline="") as f:pp=list(csv.DictReader(f))
    assert len(pp)==2 and all(r["pass_raw"]=="1" for r in pp)
    with (HERE/"short_engineering_tests.csv").open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,checks[0].keys(),lineterminator="\n");w.writeheader();w.writerows(checks)
    result=dict(successful_smokes=5,segments_each=10,failed_originals=5,raw_processes=10,
        raw_files=sum(int(r["raw_files"])+int(r["supplemental_files"]) for r in proof),raw_errors=0,portable_processes=2,portable_renamed_root=True,
        portable_program_sha256=hashlib.sha256(program).hexdigest())
    (HERE/"short_test_receipt.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result,indent=2))

if __name__=="__main__":main()
