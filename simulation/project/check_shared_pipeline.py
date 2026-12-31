"""Check the guest-produced input, timing DMA and returned output tiles."""

import argparse
import json
import struct
from pathlib import Path

from check_run import read_stats, require


def check(run):
    info = json.loads((run / "run.json").read_text())
    require(info["cause"] == "guest verified both output tiles", "Guest verification did not finish")
    stats = read_stats(run / "stats.txt")
    expected_dma = {"readRequests": 12, "readResponses": 12, "writeRequests": 32,
                    "writeResponses": 32, "completedTiles": 2}
    observed = {name: int(stats[f"system.npu.{name}"]) for name in expected_dma}
    require(observed == expected_dma, f"Unexpected DMA counters: {observed}")
    rejected = int(stats["system.npu.rejected"])
    require(rejected == int(stats["system.npu.retries"]), "An unserved DMA retry remains")

    # The guest uses W = I and generates two distinct signed INT8 tiles.
    expected = [(17 * i) & 255 for i in range(256)] + [(i + 1) & 255 for i in range(256)]
    expected = [i - 256 if i >= 128 else i for i in expected]
    outputs = struct.unpack("<512i", (run / "matrices.out.bin").read_bytes())
    require(list(outputs) == expected, "The memory dump differs from the software reference")
    result = dict(verified_int32=len(outputs), **observed, retries=rejected,
                  guest_signal_tick=info["workbegin"], guest_verified_tick=info["roi_end"])
    (run / "checks.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    check(parser.parse_args().run)
