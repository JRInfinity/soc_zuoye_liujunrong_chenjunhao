
"""Index exact rerun and audit dependencies, retaining only project-relative names."""
from pathlib import Path
from prepare import DIR, PROJECT, SOURCE, digest, write_csv

DEPENDENCIES=("check_run.py","media_crossover.py","media_order_cross_metrics.py","media_feedback_cap_metrics.py",
              "media_qos_metrics.py","scale_metrics.py","phase_reversal_stage1_metrics.py",
              "memctrl_evidence_scan.py","memctrl_evidence_analyze.py","npu/dma_budget.cc","npu/tile_npu.cc")

def main():
    paths=[PROJECT/n for n in DEPENDENCIES]
    paths.extend(SOURCE/n for n in ("system_dynamic.py","dynamic.S","audit.py","run.py","build_commands.txt","versions.txt"))
    paths.extend(p for p in DIR.iterdir() if p.suffix in (".py",".sh",".S",".diff",".md") and p.is_file())
    rows=[]
    for p in paths:
        rows.append(dict(path=p.relative_to(PROJECT).as_posix(),bytes=p.stat().st_size,sha256=digest(p)))
    write_csv(DIR/"source_versions.csv",rows)

if __name__=="__main__":
    main()
