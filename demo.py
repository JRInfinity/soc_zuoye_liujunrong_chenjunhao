"""Feed a deterministic, synthetic CPU workload to the experiment controller."""
from model.runner import Controller, Snapshot, WINDOW_US, PERIOD_CYCLES, BANKS, grant


def example():
    """Keep the bank positions fixed and change CPU reads. The phase is not an input."""
    banks = [[0] * BANKS for _ in range(6)]
    cpu = [[0] * 4 for _ in range(4)]
    def point(t):
        return Snapshot(t, tuple(map(tuple, banks)), tuple(map(tuple, cpu)))
    yield "start", point(0)
    pattern = [
        ("one reader", 670, 0),
        ("two readers", 670, 680),
        ("dense", 670, 1420),
        ("compute", 0, 0),
    ]
    t = 0
    for name, count0, count2 in pattern:
        for _ in range(6):
            t += WINDOW_US
            for i, count in enumerate((count0, 0, count2, 0)):
                banks[i][1 if i == 2 else 0] += count
                cpu[i][0] += 30000
                cpu[i][1] += 100000
                cpu[i][2] += count
                cpu[i][3] += count * 140000
            banks[4][0] += 700
            banks[5][1] += 700
            yield name, point(t)


def run():
    ctl = Controller()
    snapshots = list(example())
    rows = []
    for j, (label, snap) in enumerate(snapshots):
        dec = ctl.sample(snap, final=(j == len(snapshots) - 1))
        if dec is None:
            continue
        # Synthetic, continuously backlogged candidates at 1 GHz.
        # Each candidate is evaluated against the mask applied after the last cut.
        slots_per_us = 1000 // PERIOD_CYCLES
        sent = blocked = video = 0
        for slot in range(WINDOW_US * slots_per_us):
            winner = ("isp" if slot % 10 == 0 else "display" if slot % 10 == 1
                      else f"npu{slot % 2}")
            issued = grant(winner, ctl.mask(snap.us + slot // slots_per_us))
            if issued is None:
                blocked += 1
            elif issued in ("isp", "display"):
                video += 1
            else:
                sent += 1
        rows.append((snap.us, label, dec["P"] or "NA", ctl.width, sent, blocked, video))
    return rows


if __name__ == "__main__":
    print("Synthetic counters and candidate stream (not measured gem5 throughput)")
    print("time_us  observed phase    P    pause_us  granted   skipped   video")
    last = None
    for t, name, p, width, sent, blocked, video in run():
        if (name, p, width) != last:
            print(f"{t:7}  {name:15} {p:4} {width:9} {sent:8} {blocked:9} {video:7}")
        last = name, p, width
