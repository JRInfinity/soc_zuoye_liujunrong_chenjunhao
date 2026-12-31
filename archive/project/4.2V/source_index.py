
"""Fingerprint the exact project inputs and batch tools used for reruns and review."""
from pathlib import Path
from prepare import DIR, PROJECT, V41, V42, digest, write_csv

def main():
    old=("pointer_chase.S","phase_reversal_stage4a_seed.py","phase_reversal_stage4a_probe_config.py",
         "check_run.py","media_order_cross_metrics.py","memctrl_evidence_scan.py","memctrl_evidence_analyze.py",
         "scale_metrics.py","media_qos_metrics.py","media_feedback_cap_metrics.py","phase_reversal_stage1_metrics.py",
         "npu/dma_budget.cc","npu/tile_npu.cc","npu/stream_dma.cc")
    paths=[PROJECT/f for f in old]
    paths.extend((V41/"dynamic.S",V42/"system_sample.py",V42/"controller.diff"))
    paths.extend(p for p in DIR.iterdir() if p.is_file() and
                 (p.suffix in (".py",".sh",".S",".diff",".md") or p.name in ("preflight.txt","build_commands.txt","toolchain.txt")))
    paths.extend(f for f in (DIR/"seeds").glob("*/*") if f.is_file())
    write_csv(DIR/"source_fingerprints.csv",[dict(path=p.relative_to(PROJECT).as_posix(),bytes=p.stat().st_size,
                                                   sha256=digest(p)) for p in sorted(paths)])

if __name__=="__main__":
    main()
