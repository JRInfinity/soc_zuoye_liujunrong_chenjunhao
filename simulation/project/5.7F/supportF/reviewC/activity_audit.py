"""Independent schedule and observed gate checks for the 5.7B mechanisms."""

from collections import Counter
from fractions import Fraction

import audit57 as legacy
import raw_counters as raw
from raw_counters import check, US


PERIOD = 40
SEGMENT_US = 100
MASK_LATTICE = 20
SLOT_PS = PERIOD * 1000
START = legacy.START
END = legacy.END


def action(mode, matched, recent, p_known, previous):
    quiet = dense = 0
    for i, (reads, targets, inst) in enumerate(recent):
        bit = 1 << i
        if not matched & bit or inst <= 0:
            continue
        if reads == targets == 0 or (32 <= reads < 800 and 32 <= targets < 1024 and
                                     1000 * reads <= 24 * inst):
            quiet |= bit
        if reads >= 1024 or (reads >= 256 and targets >= 1536):
            dense |= bit
    if not p_known:
        width = previous
    elif not matched:
        width = 0
    elif mode == "p840":
        width = 8
    elif mode == "p1240":
        width = 12
    elif mode in ("relax40", "joint40") and quiet == matched:
        width = 0
    elif mode in ("boost40", "joint40") and dense:
        width = 12
    else:
        width = 4
    return quiet, dense, width


def check_decisions(directory, mode, points, rows):
    actual = legacy.readlog(directory, "bank_decisions")
    check([r["k"] for r in actual] == list(range(5, 400)), directory, "395 nonterminal decisions")
    width = 0
    check(tuple(points[0].get(k) for k in ("activity_before_width", "activity_width", "effective_width_us")) ==
          (0, 0, 0), directory, "initial hard gate width")
    for idx, row in enumerate(rows, 1):
        row["width"] = width
        row["gate"] = int(width != 0)
        matched = 0
        recent = [[row[f"cpu{i}_{field}"] for field in ("reads", "targets", "inst")] for i in range(4)]
        for i in range(4):
            overlaps = [row[f"R{i}{device}"] for device in range(2)]
            if any(v != "NA" and Fraction(v) > Fraction(17, 20) for v in overlaps):
                matched |= 1 << i
        quiet, dense, next_width = action(mode, matched, recent, row["P"] != "NA", width)
        row.update(matched=matched, quiet=quiet, dense=dense, next_width=next_width if 5 <= idx < 400 else "")
        wanted = next_width if 5 <= idx < 400 else width
        check(tuple(points[idx].get(k) for k in ("activity_before_width", "activity_width", "effective_width_us"))
              == (width, wanted, wanted), directory, "hard gate snapshot and frozen decision", idx)
        if 5 <= idx < 400:
            seen = actual[idx - 5]
            previous_five = rows[idx - 5:idx]
            vectors = []
            for i in range(6):
                per_window = [list(map(int, r[f"bank{i}"].split("|"))) for r in previous_five]
                vectors.append([sum(values) for values in zip(*per_window, strict=True)])
            r_values = [[row[f"R{i}{j}"] for j in range(2)] if row["p_valid"] & (1 << i) else []
                        for i in range(4)]
            observations = [[row[f"cpu{i}_targets"], row[f"cpu{i}_target_ticks"]] for i in range(4)]
            signal = row["S"]
            expected = dict(
                k=idx, j=idx + 1, t=idx * SEGMENT_US, prev_gate=int(width != 0), on=int(next_width != 0),
                prev_period=PERIOD, period=PERIOD, last=0, used=0, high=int(signal != "NA" and
                    Fraction(signal) > Fraction(28, 25)), pulse=0, same=0, close=0, cap=0, reason="disabled",
                p_valid=row["p_valid"], s_valid=row["s_valid"], leader=row["s_cpu"], vectors=vectors,
                observations=observations, n=list(map(sum, vectors)), R=r_values,
                Si=["" if row[f"S{i}"] == "NA" else row[f"S{i}"] for i in range(4)],
                S="" if signal == "NA" else signal, P="" if row["P"] == "NA" else row["P"],
                recent=recent, matched=matched, quiet=quiet, dense=dense, prev_width=width, width=next_width,
            )
            for key, value in expected.items():
                check(seen.get(key) == value, directory, "decision input/result", idx, key, value, seen.get(key))
            width = next_width


def applied_mask(width, time_us):
    if time_us % MASK_LATTICE >= width:
        return 0
    return 1 << (time_us // MASK_LATTICE % 2)


def reconstruct_gate(directory, schema, fine, rows, period):
    check(period == PERIOD, directory, "activity mode must keep the period at 40")
    check(len(rows) == 400, directory, "activity segment count")
    encountered = [(r["tick"] - START) // US for r in fine]
    expected = [t for t in range(40_000) if t % MASK_LATTICE in (0, 4, 8, 12)] + [40_000]
    check(encountered == expected, directory, "activity edge coverage", len(encountered))
    width_ledger = legacy.readlog(directory, "activity_edges")
    check(len(width_ledger) == len(fine), directory, "one width ledger row per real probe edge")
    for p, t, saved in zip(fine, encountered, width_ledger, strict=True):
        k = min(t // SEGMENT_US, 399)
        width = rows[k]["width"]
        before_width = rows[k - 1]["width"] if 0 < t < 40_000 and t % SEGMENT_US == 0 else width
        expected = dict(t=t, hard=int(t % SEGMENT_US == 0), before_width=before_width, width=width,
                        before_on=int(before_width != 0), on=int(width != 0), mask_before=p["gate"]["mask"],
                        mask_after=p["after"][0], next_slot=p["gate"]["next_slot"], period=PERIOD,
                        effective_width_us=width, width_changed=int(before_width != width),
                        mask_changed=int(p["gate"]["mask"] != p["after"][0]))
        for key, value in expected.items():
            check(saved.get(key) == value, directory, "activity width edge", t, key, value, saved.get(key))
    first_blocks = []
    first_releases = []
    release = None
    gate_changes = []
    gate_by_window = [Counter() for _ in rows]
    previous_mask = 0
    for t, left, right in zip(encountered[:-1], fine[:-1], fine[1:], strict=True):
        index = t // SEGMENT_US
        width = rows[index]["width"]
        mask = applied_mask(width, t)
        before, after = left["gate"], right["gate"]
        check(0 <= t < 40_000 and START + t * US == left["tick"], directory, "exact edge tick", t)
        check((before["mask"], after["mask"], left["after"], left["after_period"]) ==
              (previous_mask, mask, [mask, 0], period), directory, "real gate settings", t, width, mask)
        check(before["period"] == after["period"] == period and not (before["borrow"] or after["borrow"]),
              directory, "fixed period or non-borrowing changed", t)
        first = before["next_slot"]
        check(first == left["tick"] + SLOT_PS and after["next_slot"] == right["tick"] + SLOT_PS, directory,
              "boundary action preserved the pending slot", t, first)
        delta = raw.gate_interval(left, right)
        slots = (right["tick"] - left["tick"]) // SLOT_PS
        check(min(delta.values()) >= 0 and delta["slots"] == slots, directory, "slot count and time lattice", t)
        check(delta["natural_idle"] + sum(v for k, v in delta.items() if k.startswith("candidate")) == slots and
              delta["natural_idle"] + delta["gate_idle"] + delta["grants"] == slots and
              delta["grants"] == sum(v for k, v in delta.items() if k.startswith("grant") and k != "grants") and
              delta["gate_idle"] == delta["blocked0"] + delta["blocked1"] and
              not (delta["borrowed0"] or delta["borrowed1"]),
              directory, "natural/forced/grant opportunity accounting", t)
        for device in range(2):
            candidate = delta[f"candidate{device}"]
            dropped = delta[f"blocked{device}"]
            granted = delta[f"grant{device}"]
            check(dropped == (candidate if mask & (1 << device) else 0) and granted == candidate - dropped,
                  directory, "NPU eligible opportunity", t, device, mask, candidate, dropped, granted)
            if mask & (1 << device):
                gate_by_window[index][f"masked_slots{device}"] += slots
                gate_by_window[index][f"masked_ps{device}"] += right["tick"] - left["tick"]
        for source in ("isp", "display"):
            check(delta[f"grant_{source}"] == delta[f"candidate_{source}"],
                  directory, "video unaffected by the NPU mask", t, source)
        gate_by_window[index].update(delta)
        if mask != previous_mask:
            gate_changes.append(dict(tick=left["tick"], next_slot=first, period=period, initial_period=period,
                                     mask=mask, initial_mask=previous_mask))
        if delta["gate_idle"] and (not first_blocks or first_blocks[-1][0] != index):
            first_blocks.append((index, left["tick"], right["tick"], mask))
        if t % SEGMENT_US == 0:
            old_width = rows[index - 1]["width"] if index else 0
            if old_width and not width:
                release = (t, old_width)
            elif width:
                release = None
        if release:
            decision_t, old_width = release
            prior_mask = applied_mask(old_width, t)
            device = prior_mask.bit_length() - 1
            if prior_mask and delta[f"grant{device}"]:
                first_releases.append((decision_t, old_width, device, left["tick"], right["tick"]))
                release = None
        previous_mask = mask
    raw.control_ledger(directory, schema, gate_changes)
    check(fine[-1]["after"] == [previous_mask, 0] and fine[-1]["after_period"] == period, directory,
          "ROI endpoint mutated the scheduled action")
    for row, counts in zip(rows, gate_by_window, strict=True):
        check(all(row[k] == counts[k] for k in raw.GATE), directory, "fine vs hard snapshots", row["slice"])
        expected_ticks = (SEGMENT_US // MASK_LATTICE) * row["width"] * US
        check(counts["masked_ps0"] + counts["masked_ps1"] == expected_ticks, directory,
              "sum of real applied mask dwell", row["slice"])
        row.update({k: counts[k] for k in ("masked_ps0", "masked_ps1", "masked_slots0", "masked_slots1")})
        row["first_block_tick"] = 0
        row["first_release_tick"] = 0
    verify_openings(directory, schema, rows, first_blocks)
    verify_releases(directory, schema, rows, first_releases)
    return len(gate_changes), len(first_blocks)


def verify_openings(directory, schema, rows, first_blocks):
    first_block = legacy.readlog(directory, "first_block")
    check(len(first_block) == len(first_blocks), directory, "first blocked evidence count")
    for (t, pre, post), (index, lower, upper, mask) in zip(first_block, first_blocks, strict=True):
        before, after = [raw.fields(schema["gate"], value) for value in (pre, post)]
        device = mask.bit_length() - 1
        increments = {"slots", "gate_idle", f"blocked{device}", f"candidate{device}"}
        check(t == index * SEGMENT_US and lower < after["tick"] <= upper and
              before["next_slot"] == after["tick"] and after["next_slot"] == after["tick"] + SLOT_PS and
              before["mask"] == after["mask"] == mask and
              all(after[key] - before[key] == int(key in increments) for key in raw.GATE),
              directory, "first real blocked candidate", index, before, after)
        rows[index]["first_block_tick"] = after["tick"]
    openings = legacy.readlog(directory, "openings")
    check(len(openings) == len(rows), directory, "four real opening events in every window")
    for idx, (row, (logged_slice, events)) in enumerate(zip(rows, openings, strict=True)):
        check(logged_slice == idx + 1 and len(events) == 4, directory, "opening sequence length", idx + 1)
        for nth, event in enumerate(events, 1):
            event = raw.fields(schema["gate"], event)
            expected_tick = START + idx * raw.STEP + nth * SLOT_PS
            mask = applied_mask(row["width"], idx * SEGMENT_US)
            check(event["tick"] == expected_tick and event["next_slot"] == expected_tick + SLOT_PS and
                  event["mask"] == mask and event["period"] == PERIOD and
                  event["slots"] == 2500 * idx + nth,
                  directory, "scheduled opening slot, absolute event count and gate", idx + 1, nth, event)


def verify_releases(directory, schema, rows, expected):
    """A local candidate witness, with no claim about a parallel trajectory."""
    release_log = legacy.readlog(directory, "first_release")
    witness_log = legacy.readlog(directory, "release_witness")
    check(len(release_log) == len(witness_log) == len(expected), directory, "release witness coverage",
          len(release_log), len(witness_log), len(expected))
    for (t, pre, post), witness, (decision_t, old_width, device, left, right) in zip(
            release_log, witness_log, expected, strict=True):
        before, after = [raw.fields(schema["gate"], value) for value in (pre, post)]
        slot = after["tick"]
        allowed = {f"grant{device}", f"candidate{device}", "grants", "slots"}
        check(t == decision_t and left < slot <= right and before["next_slot"] == slot and
              after["next_slot"] == slot + SLOT_PS and before["mask"] == after["mask"] == 0 and
              all(after[k] - before[k] == int(k in allowed) for k in raw.GATE), directory,
              "first released candidate strictly inside the old-width interval", t, slot)
        check((witness["decision_t"], witness["old_width_us"], witness["slot"],
               witness["npu"], witness["local_prior_mask"]) == (t, old_width, slot, device, 1 << device),
              directory, "release witness raw identity", t, slot)
        rows[t // SEGMENT_US]["first_release_tick"] = slot
