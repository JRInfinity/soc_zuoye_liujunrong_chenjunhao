"""Independent width decision reconstruction and measured opportunity checks."""

from collections import Counter
from fractions import Fraction

import activity_audit as prior
import audit57 as legacy
import raw_counters as raw

US = raw.US
STEP = raw.STEP
START = legacy.START
PERIOD = 40
SLOT = 40_000
MODES = {"zero20": 20, "multi12": 20}
WIDTHS = (0, 4, 8, 12, 16, 20)
check = raw.check


def decision(mode, overlaps, recent, previous):
    """Evaluate exact overlap and the current 100us activity at one boundary."""
    matched = quiet = dense = active = 0
    for cpu, (ratios, (reads, targets, inst)) in enumerate(zip(overlaps, recent, strict=True)):
        if not any(ratio > Fraction(17, 20) for ratio in ratios):
            continue
        bit = 1 << cpu
        matched |= bit
        if inst > 0:
            if reads == targets == 0:
                quiet |= bit
            if reads >= 1024 or (reads >= 256 and targets >= 1536):
                dense |= bit
            elif reads or targets:
                active |= bit
    if not any(overlaps):
        width = previous
    elif not matched:
        width = 0
    elif dense:
        width = MODES[mode]
    elif quiet == matched:
        width = 0
    elif mode == "multi12" and active.bit_count() >= 2:
        width = 12
    else:
        width = 4
    return matched, quiet, dense, active, width


def check_decisions(directory, mode, points, rows):
    log = legacy.readlog(directory, "bank_decisions")
    check([entry["k"] for entry in log] == list(range(5, 400)), directory, "395 online decision snapshots")
    hard_keys = ("activity_before_width", "activity_width", "effective_width_us")
    check(tuple(points[0][key] for key in hard_keys) == (0, 0, 0), directory, "initial applied width")
    width = 0
    for k, (point, row) in enumerate(zip(points[1:], rows, strict=True), 1):
        row.update(width=width, gate=int(width != 0))
        overlaps = [[Fraction(row[f"R{i}{j}"]) for j in range(2)] if row["p_valid"] & (1 << i) else []
                    for i in range(4)]
        recent = [[row[f"cpu{i}_{field}"] for field in ("reads", "targets", "inst")] for i in range(4)]
        matched, quiet, dense, active, candidate = decision(mode, overlaps, recent, width)
        applicable = 5 <= k < 400
        next_width = candidate if applicable else width
        row.update(matched=matched, quiet=quiet, dense=dense, next_width=candidate if applicable else "")
        if mode == "multi12":
            row["active_mask"] = active
        check(tuple(point[key] for key in hard_keys) == (width, next_width, next_width),
              directory, "applied decision point", k, width, candidate)
        if applicable:
            vectors = []
            for source in range(6):
                window = [list(map(int, sample[f"bank{source}"].split("|"))) for sample in rows[k - 5:k]]
                vectors.append([sum(bank) for bank in zip(*window, strict=True)])
            signal = row["S"]
            wanted = dict(
                k=k, j=k + 1, t=k * 100, prev_gate=int(width != 0), on=int(candidate != 0),
                prev_period=PERIOD, period=PERIOD, last=0, used=0,
                high=int(signal != "NA" and Fraction(signal) > Fraction(28, 25)),
                pulse=0, same=0, close=0, cap=0, reason="disabled",
                p_valid=row["p_valid"], s_valid=row["s_valid"], leader=row["s_cpu"], vectors=vectors,
                observations=[[row[f"cpu{i}_targets"], row[f"cpu{i}_target_ticks"]] for i in range(4)],
                n=list(map(sum, vectors)), R=[list(map(str, ratios)) for ratios in overlaps],
                Si=["" if row[f"S{i}"] == "NA" else row[f"S{i}"] for i in range(4)],
                S="" if signal == "NA" else signal, P="" if row["P"] == "NA" else row["P"],
                recent=recent, matched=matched, quiet=quiet, dense=dense, prev_width=width, width=candidate,
            )
            if mode == "multi12":
                wanted["active_mask"] = active
            observed = log[k - 5]
            difference = [(key, expected, observed.get(key)) for key, expected in wanted.items()
                          if observed.get(key) != expected]
            check(not difference, directory, "decision inputs and result", k, difference[:2])
        width = next_width


def mask_at(width, time_us):
    """Mask following an event-after boundary, including direct width-20 handoff."""
    return 1 << (time_us // 20 % 2) if time_us % 20 < width else 0


def reconstruct(directory, schema, fine, rows, period):
    check(period == PERIOD and len(rows) == 400, directory, "fixed period and ROI length")
    times = [(edge["tick"] - START) // US for edge in fine]
    check(times == list(range(0, 40_001, 4)), directory, "4us edge lattice through terminal point", len(times))
    width_ledger = legacy.readlog(directory, "activity_edges")
    check(len(width_ledger) == len(fine), directory, "activity edge coverage")
    counts = [Counter() for _ in rows]
    previous_mask = 0
    changes = []
    first_blocks = []
    first_releases = []
    release = None
    for idx, (time, left, entry) in enumerate(zip(times, fine, width_ledger, strict=True)):
        k = min(time // 100, len(rows) - 1)
        width = rows[k]["width"]
        before_width = rows[k - 1]["width"] if 0 < time < 40_000 and time % 100 == 0 else width
        terminal = time == 40_000
        expected = previous_mask if terminal else mask_at(width, time)
        before = left["gate"]
        check(left["tick"] == START + time * US and before["tick"] == left["tick"],
              directory, "real edge time", time)
        check(before["mask"] == previous_mask and left["after"] == [expected, 0]
              and before["period"] == left["after_period"] == period and not before["borrow"],
              directory, "pre/post real gate state", time, previous_mask, expected)
        first = before["next_slot"]
        check(first == left["tick"] + SLOT, directory, "already-scheduled opportunity", time, first)
        expected_ledger = dict(t=time, hard=int(time % 100 == 0), before_width=before_width, width=width,
                               before_on=int(before_width != 0), on=int(width != 0), mask_before=previous_mask,
                               mask_after=expected, next_slot=first, period=period, effective_width_us=width,
                               width_changed=int(before_width != width), mask_changed=int(previous_mask != expected))
        difference = [key for key, value in expected_ledger.items() if entry.get(key) != value]
        check(not difference, directory, "activity edge record", time, difference)
        if terminal:
            break
        right = fine[idx + 1]
        count = raw.gate_interval(left, right)
        slots = (right["tick"] - left["tick"]) // SLOT
        check(min(count.values()) >= 0 and count["slots"] == slots and right["gate"]["mask"] == expected,
              directory, "opportunity lattice and mask persisted through the right edge", time)
        check(count["natural_idle"] + sum(v for key, v in count.items() if key.startswith("candidate")) == slots
              and count["natural_idle"] + count["gate_idle"] + count["grants"] == slots
              and count["grants"] == sum(count[key] for key in ("grant0", "grant1", "grant_isp", "grant_display"))
              and count["gate_idle"] == count["blocked0"] + count["blocked1"]
              and not (count["borrowed0"] or count["borrowed1"]),
              directory, "candidate/grant/idle accounting", time)
        for dev in range(2):
            blocked = count[f"candidate{dev}"] if expected & (1 << dev) else 0
            check(count[f"blocked{dev}"] == blocked and count[f"grant{dev}"] == count[f"candidate{dev}"] - blocked,
                  directory, "native NPU opportunity restriction", time, dev)
            if expected & (1 << dev):
                counts[k][f"masked_slots{dev}"] += slots
                counts[k][f"masked_ps{dev}"] += right["tick"] - left["tick"]
        for source in ("isp", "display"):
            check(count[f"grant_{source}"] == count[f"candidate_{source}"], directory, "RT video unchanged", source, time)
        counts[k].update(count)
        if previous_mask != expected:
            changes.append(dict(tick=left["tick"], next_slot=first, period=period, initial_period=period,
                                mask=expected, initial_mask=previous_mask))
        if count["gate_idle"] and (not first_blocks or first_blocks[-1][0] != k):
            first_blocks.append((k, left["tick"], right["tick"], expected))
        if time % 100 == 0:
            if before_width and not width:
                release = (time, before_width)
            elif width:
                release = None
        if release:
            decision_time, old_width = release
            old_mask = mask_at(old_width, time)
            if old_mask and count[f"grant{old_mask.bit_length() - 1}"]:
                first_releases.append((decision_time, old_width, old_mask.bit_length() - 1,
                                       left["tick"], right["tick"]))
                release = None
        previous_mask = expected

    raw.control_ledger(directory, schema, changes)
    for row, counts_in_slice in zip(rows, counts, strict=True):
        check(all(row[key] == counts_in_slice[key] for key in raw.GATE),
              directory, "native 100us snapshot vs 4us gates", row["slice"])
        check(counts_in_slice["masked_ps0"] + counts_in_slice["masked_ps1"] == 5 * row["width"] * US,
              directory, "executed mask duration", row["slice"])
        row.update({key: counts_in_slice[key] for key in ("masked_ps0", "masked_ps1", "masked_slots0", "masked_slots1")})
        row["first_block_tick"] = row["first_release_tick"] = 0
    prior.verify_openings(directory, schema, rows, first_blocks)
    prior.verify_releases(directory, schema, rows, first_releases)
    return len(changes), len(first_blocks)

