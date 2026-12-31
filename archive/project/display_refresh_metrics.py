"""Join actual Display deadlines, fragment timestamps and per-rank refresh events."""

import argparse
import csv
import gzip
import math
import re
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from display_refresh_replay import DISPLAY, SOURCES
from media_boundary import PROJECT, SLICE_TICKS, atomic_csv, csv_rows, successful
from media_crossover import info, opportunities
from media_crossover_report import configuration
from media_order_cross_metrics import FIELDS, blocks, snapshots
from scale_metrics import REGION, SNAP, check, integer

FRAGMENTS = 90
FRAGMENT_BYTES = 64
LINES = 1377
SLICE_COUNT = 170
BANDS = ((0, 100), (100, 200), (200, 300), (300, 400), (400, 600), (600, None))
ANCHORS = {"slack": (381, 1, 1, 6, 451_000), "slack_npu_rr": (270, 1, 0, 4, 439_000)}


@dataclass(frozen=True)
class Point:
    sequence: int
    tick: int


@dataclass
class Fragment:
    grant: Point = None
    accept: Point = None
    response: Point = None


@dataclass
class Refresh:
    due: Point
    start: Point = None
    done: Point = None


@dataclass(frozen=True)
class Mapping:
    base: int
    row_buffer: int
    banks: int
    ranks: int
    rows_per_bank: int
    ring: int
    range_base: int
    range_end: int

    def address(self, line, offset):
        phys = self.base + self.ring_offset(line) + offset
        check(self.range_base <= phys < self.range_end and phys % FRAGMENT_BYTES == 0, f"Invalid DRAM address {phys:#x}")
        slot = (phys - self.range_base) // self.row_buffer
        above_bank, bank = divmod(slot, self.banks)
        row, rank = divmod(above_bank, self.ranks)
        return phys, rank, bank, row % self.rows_per_bank

    def ring_offset(self, line):
        return line % self.ring * FRAGMENTS * FRAGMENT_BYTES


def mapping(path):
    cfg = configuration(path)
    dram, screen = cfg["system.mem_ctrl.dram"], cfg["system.stream1"]
    devices, bits, burst, device_row, banks, ranks = (dram.getint(x) for x in ("devices_per_rank", "device_bus_width",
        "burst_length", "device_rowbuffer_size", "banks_per_rank", "ranks_per_channel"))
    base, end = map(int, dram["range"].split(":"))
    row_buffer = devices * device_row
    regions = {name: (int(start), int(size), int(id_)) for start, size, name, id_ in REGION.findall((path / "simulation.log").read_text())}
    display, size, requester = regions["system.stream1"]
    ring = screen.getint("ring_lines")
    check(dram["addr_mapping"] == "RoRaBaCoCh" and base == 0 and end & (end-1) == 0 and ranks == 2 and devices*bits*burst//8 == FRAGMENT_BYTES and
          screen.getint("width")*screen.getint("pixel_bytes") == FRAGMENTS*FRAGMENT_BYTES and ring*FRAGMENTS*FRAGMENT_BYTES == size and
          requester == 22 and end % (row_buffer*banks*ranks) == 0, f"Address mapping changed: {path}")
    return Mapping(display, row_buffer, banks, ranks, end//(row_buffer*banks*ranks), ring, base, end)


def refresh_intervals(path, data):
    records = {rank: [] for rank in range(2)}
    last = 0
    orphans = Counter()
    for row in csv_rows(path / "refresh_events.csv"):
        rank, tick, sequence = (int(row[k]) for k in ("rank", "tick", "sequence"))
        item = records[rank]
        check(sequence > last, f"Native event order changed: {path}")
        last = sequence
        mark = Point(sequence, tick)
        if row["event"] == "Refresh due":
            check(not item or item[-1].done is not None and item[-1].done.tick <= tick, f"Overlapping due events on rank {rank}: {path}")
            item.append(Refresh(mark))
        elif not item:
            # Debug observation can start after a due event already in progress.
            check(tick < data["workbegin"], f"Missing due event in observed window: {path}")
            orphans[rank] += 1
        elif row["event"] == "Refreshing":
            check(item[-1].start is None and mark.tick >= item[-1].due.tick, f"Misordered refresh start: {path}")
            item[-1].start = mark
        else:
            active = item[-1]
            check(active.start is not None and active.done is None and active.start.tick <= tick == int(row["done_tick_from_message"]),
                  f"Misordered native refresh completion: {path}")
            active.done = mark
    end = data["roi_end"]
    for rank, events in records.items():
        check(len(events) > 2000 and events[0].due.tick < data["workbegin"] and events[-1].due.tick > end - 15_600_000,
              f"Missing whole-window native refresh data on rank {rank}: {path}")
        check(all(e.done for e in events[:-1]), f"Refresh stream has an unpaired interior event: {path} rank={rank}")
    return records, orphans


class RefreshIndex:
    def __init__(self, states, roi_end):
        self.cutoff = roi_end
        self.due = {r: [s.due.tick for s in windows] for r, windows in states.items()}
        self.done = {r: [s.done.tick if s.done else roi_end+1 for s in windows] for r, windows in states.items()}
        self.start = {r: [s.start.tick for s in windows if s.start] for r, windows in states.items()}

    def exposure(self, rank, accept, response):
        due, start, done = self.due[rank], self.start[rank], self.done[rank]
        ix = bisect_right(due, accept) - 1
        active = ix >= 0 and accept < done[ix]
        refreshing = active and ix < len(start) and start[ix] <= accept
        after = ix+1 < len(due) and due[ix+1] < response
        return active, refreshing, not active and after

    def overlap(self, rank, accept, response):
        if response <= accept:
            return False, False
        ix = bisect_right(self.done[rank], accept)
        return tuple(ix < len(starts[rank]) and starts[rank][ix] < response for starts in (self.due, self.start))


def compare_run(path, source):
    actual, old = info(path), info(source)
    check(actual == old, f"Replay changed window, runtime configuration, periodic track or endpoint snapshots: {path}")
    cfg, orig = configuration(path), configuration(source)
    check(cfg.sections() == orig.sections(), f"Replay changed simulator object list: {path}")
    diffs = {(section, k) for section in cfg.sections() for k in cfg[section].keys() | orig[section].keys()
             if cfg[section].get(k) != orig[section].get(k)}
    guard_key = "system.dma_budget", "media_guard_tail"
    if guard_key in diffs:
        section, key = guard_key
        check(key not in orig[section] and cfg[section].getint(key) == 0, f"Replay changed guard behavior: {path}")
        diffs.remove(guard_key)
    check(diffs <= {(f"system.stream{j}", k) for j in range(2) for k in ("trace_first", "trace_count")}, f"Unexpected config changes: {path}: {diffs}")
    check(mapping(path) == mapping(source) and snapshots(path) == snapshots(source), f"Replay changed addresses or NPU progress: {path}")
    a, b = blocks(path), blocks(source)
    check(len(a) == len(b) == SLICE_COUNT, f"Incomplete absolute statistics: {path}")
    previous = 0
    for i, (measured, archived, planned) in enumerate(zip(a, b, opportunities(actual["replay_periods"], actual), strict=True), 1):
        check(all(integer(measured, key) == integer(archived, key) for key in FIELDS), f"Original workload differs: {path} interval {i}")
        slots = integer(measured, "system.dma_budget.slots")
        check(slots - previous == planned["expected_slots"], f"Unexpected gate opportunity count: {path} interval {i}")
        previous = slots
    return actual, a


def screen_events(path):
    deadlines, fragments = {}, defaultdict(dict)
    previous = Point(0, 0)
    with gzip.open(path / "display_events.csv.gz", "rt", encoding="utf-8", newline="") as stream:
        for raw in csv.DictReader(stream):
            event = raw.pop("event")
            row = {k: int(v) for k, v in raw.items()}
            line, offset = row["line"], row["offset"]
            point = Point(row["sequence"], row["tick"])
            check(point.sequence > previous.sequence and point.tick >= previous.tick, f"Screen event order changed: {path}:{line}")
            previous = point
            if event in ("consume", "underflow"):
                check(line not in deadlines, f"Repeated Display deadline: {path}:{line}")
                deadlines[line] = row | {"event": event}
            if event not in ("grant", "accept", "response", "reject"):
                continue
            check(0 <= offset < FRAGMENTS*FRAGMENT_BYTES and offset % FRAGMENT_BYTES == 0, f"Invalid fragment: {path}:{line}:{offset}")
            packet = fragments[line].setdefault(offset, Fragment())
            if event == "reject":
                check(packet.grant and not packet.accept, f"Invalid retained packet order: {path}:{line}:{offset}")
                continue
            check(getattr(packet, event) is None and (event == "grant" or packet.grant) and
                  (event != "response" or packet.accept), f"Missing/duplicated transport event: {path}:{line}:{offset}")
            setattr(packet, event, point)
    check(sorted(deadlines) == list(range(LINES)), f"Missing or repeated raster indices: {path}")
    return deadlines, fragments


def archived_losses(source, deadlines, fragments):
    old = {}
    with (source / "simulation.log").open("rb") as stream:
        for line in stream:
            if not (match := DISPLAY.fullmatch(line.rstrip())):
                continue
            index, event, tick, _, offset, queue, ready, issued, received, _ = match.groups()
            index, tick, offset = int(index), int(tick), int(offset)
            if event == b"underflow":
                check(index not in old, f"Duplicate archived line: {source}:{index}")
                old[index] = tick, int(queue), int(ready), int(issued), int(received)
            elif event in (b"grant", b"accept", b"response"):
                point = getattr(fragments[index][offset], event.decode())
                check(point and point.tick == tick, f"Archived detailed fragment differs: {source}:{index}:{offset}:{event}")
    observed = {line: tuple(row[k] for k in ("tick", "queue", "ready", "issued", "received")) for line, row in deadlines.items()
                if row["event"] == "underflow"}
    check(observed == old, f"Replay changed which archived lines were late or their loss snapshots: {source}")
    return min((event[0] for event in old.values()), default=None)


def add_fragment_fields(row, prefix, fragment_info, cutoff):
    fields = ("offset", "address", "rank", "bank", "row", "grant_tick", "accept_tick", "accept_sequence",
              "response_tick", "response_sequence", "accept_to_response_ticks", "response_minus_deadline_ticks")
    values = [""] * len(fields)
    if fragment_info:
        offset, (address, rank, bank, dram_row), fragment = fragment_info
        values[:8] = offset, f"{address:#x}", rank, bank, dram_row, fragment.grant.tick, fragment.accept.tick, fragment.accept.sequence
        if fragment.response:
            values[8:] = (fragment.response.tick, fragment.response.sequence, fragment.response.tick-fragment.accept.tick,
                          fragment.response.tick-cutoff)
    row.update({f"{prefix}_{k}": v for k, v in zip(fields, values, strict=True)})


def line_rows(case, path, data, deadlines, fragments, mapper, refresh, counts):
    deadline_counter = Counter()
    rows, late_details = [], []
    resolution = data["ticks_per_second"]
    epoch = data["stream_start"][1][SNAP.index("epoch")]
    begin, end = data["roi_start"], data["roi_end"]
    for index, event in deadlines.items():
        cutoff, cutseq = event["tick"], event["sequence"]
        expected_cutoff = epoch + ((index+1)*resolution+75*1080-1)//(75*1080)
        check(begin < cutoff <= end and cutoff == expected_cutoff and cutoff == event["deadline"], f"Rasters drifted: {path}:{index}")
        slot = (cutoff-begin-1)//SLICE_TICKS+1
        deadline_counter[slot, "rasterLines"] += 1
        lost = event["event"] == "underflow"
        deadline_counter[slot, "underflowLines" if lost else "deliveredLines"] += 1

        packets = [(offset, mapper.address(index, offset), frag) for offset, frag in fragments[index].items()]
        granted = [p for p in packets if p[2].grant.sequence < cutseq]
        accepted = [p for p in granted if p[2].accept and p[2].accept.sequence < cutseq]
        returned = [p for p in accepted if p[2].response and p[2].response.sequence < cutseq]
        check(len(packets) <= FRAGMENTS and len(granted)*FRAGMENT_BYTES == event["issued"] and
              len(returned)*FRAGMENT_BYTES == event["received"] and lost == (len(returned) < FRAGMENTS),
              f"Deadline snapshot and event order disagree: {path}:{index}")
        status = ("grant_incomplete" if len(granted) < FRAGMENTS else "accept_incomplete" if len(accepted) < FRAGMENTS
                  else "accepted_late" if lost else "on_time")
        last = max(accepted, key=lambda p: p[2].accept.sequence, default=None)
        latest = max((p for p in accepted if p[2].response), key=lambda p: p[2].response.sequence, default=None)
        full = len(accepted) == FRAGMENTS
        late_accepted = [p for p in packets if p[2].accept and (not p[2].response or p[2].response.sequence > cutseq)]
        missing = sum(p[2].accept is not None and p[2].response is None for p in packets)
        last_late = int(bool(full and lost and last in late_accepted))
        earlier_only = int(full and lost and not last_late)
        both = int(bool(last_late and any(p != last for p in late_accepted)))
        row = dict(case=case, line=index, deadline_tick=cutoff, deadline_sequence=cutseq, roi_slice=slot,
                   queue=event["queue"], category=status, underflow=int(lost), grant_count=len(granted),
                   accept_count=len(accepted), response_count=len(returned), all_accepted=int(full),
                   last_accepted_margin_ticks=cutoff-last[2].accept.tick if last else "", last_late=last_late,
                   earlier_only_late=earlier_only, last_and_earlier_late=both, late_accepted_fragments=len(late_accepted),
                   right_censored_fragments=missing,
                   same_tick_ontime_responses=sum(p[2].response.tick == cutoff for p in returned),
                   same_tick_late_responses=sum(bool(p[2].response and p[2].response.tick == cutoff) for p in late_accepted))
        add_fragment_fields(row, "last", last, cutoff)
        add_fragment_fields(row, "latest_observed", latest, cutoff)
        if full:
            frag = last[2]
            during, refreshing, after = refresh.exposure(last[1][1], frag.accept.tick, frag.response.tick if frag.response else end)
            row.update(last_due_at_accept=int(during), last_refreshing_at_accept=int(refreshing),
                       last_due_after_accept_before_response=int(after), last_right_censored=int(frag.response is None))
        else:
            row.update(last_due_at_accept="", last_refreshing_at_accept="", last_due_after_accept_before_response="", last_right_censored="")

        any_due = any_active = False
        for offset, (addr, rank, bank, dram_row), frag in late_accepted:
            actual_end = frag.response.tick if frag.response else end
            due, actual = refresh.overlap(rank, frag.accept.tick, actual_end)
            any_due |= due
            any_active |= actual
            late_details.append(dict(case=case, line=index, offset=offset, address=f"{addr:#x}", rank=rank, bank=bank, row=dram_row,
                                     accept_tick=frag.accept.tick, accept_sequence=frag.accept.sequence,
                                     response_tick=frag.response.tick if frag.response else "",
                                     response_sequence=frag.response.sequence if frag.response else "", deadline_tick=cutoff,
                                     deadline_sequence=cutseq, due_overlap=int(due), refreshing_overlap=int(actual)))
        row.update(any_late_due_overlap=int(any_due), any_late_refreshing_overlap=int(any_active))
        check(lost or not (any_due or any_active or late_accepted), f"On-time line has a late fragment: {path}:{index}")
        rows.append(row)

    prev = {}
    for interval, current in enumerate(counts, 1):
        for field in ("rasterLines", "underflowLines", "deliveredLines"):
            key = f"system.stream1.{field}"
            check(deadline_counter[interval, field] == integer(current, key)-integer(prev, key),
                  f"Display events do not match original slice totals: {path}, {interval}, {field}")
        prev = current
    return rows, late_details


def distribution(rows, key):
    durations = sorted(r[key] for r in rows if r[key] != "")
    if not durations:
        return dict(n=0, p50_ns="", p95_ns="", p99_ns="", max_ns="")
    return dict(n=len(durations), **{f"p{p}_ns": durations[math.ceil(p*len(durations)/100)-1]/1000 for p in (50, 95, 99)},
                max_ns=durations[-1]/1000)


def band(margin):
    check(margin >= 0, f"Negative margin for deadline-accepted line: {margin}")
    return next(index for index, (_, high) in enumerate(BANDS) if high is None or margin < high*1000)


def count_field(rows, key):
    return sum(int(row[key]) for row in rows)


def stratify(case, rows):
    stratified = []
    for index, (low, high) in enumerate(BANDS):
        for exposed in (0, 1):
            group = [r for r in rows if r["all_accepted"] and r["last_due_at_accept"] == exposed and band(r["last_accepted_margin_ticks"]) == index]
            stratified.append(dict(case=case, margin_ns=f"{low}-<{high}" if high is not None else f"{low}+", due_at_accept=exposed,
                                   lines=len(group), underflows=count_field(group, "underflow"), last_late=count_field(group, "last_late"),
                                   earlier_only_late=count_field(group, "earlier_only_late"),
                                   any_late_due_overlap=count_field(group, "any_late_due_overlap"),
                                   any_late_refreshing_overlap=count_field(group, "any_late_refreshing_overlap"),
                                   refreshing_at_accept=count_field(group, "last_refreshing_at_accept"),
                                   due_after_accept=count_field(group, "last_due_after_accept_before_response")))
    return stratified


def aggregate(case, path, source, old_loss, data, states, orphans, first_loss, rows, strata):
    categories = Counter(row["category"] for row in rows)
    accepted = [r for r in rows if r["all_accepted"]]
    losses = [r for r in rows if r["underflow"]]
    accepted_late = [r for r in losses if r["all_accepted"]]
    short_grants = [r for r in losses if r["category"] == "grant_incomplete"]
    missing_grants = sorted(FRAGMENTS-r["grant_count"] for r in short_grants)
    check(len(rows) == LINES and len(losses) == old_loss and len(accepted) == categories["on_time"]+categories["accepted_late"] and
          len(losses) == sum(categories[k] for k in ("grant_incomplete", "accept_incomplete", "accepted_late")),
          f"Deadline class totals do not close: {case}")
    check(sum(r["lines"] for r in strata) == len(accepted) and sum(r["underflows"] for r in strata) == len(accepted_late) and
          sum(r["last_late"] for r in strata) == count_field(accepted_late, "last_late") and
          sum(r["earlier_only_late"] for r in strata) == count_field(accepted_late, "earlier_only_late") and
          count_field(accepted_late, "last_late") + count_field(accepted_late, "earlier_only_late") == len(accepted_late),
          f"Strata and whole-window category counts disagree: {case}")
    for key in ("any_late_due_overlap", "any_late_refreshing_overlap"):
        check(sum(r[key] for r in strata) == count_field(accepted_late, key), f"Overlap deduplication differs: {case} {key}")
    stats = blocks(path)[-1]
    summary = dict(case=case, source_dir=str(source.relative_to(PROJECT)), matched_intervals=SLICE_COUNT, matched_fields=len(FIELDS),
                   slots=stats["system.dma_budget.slots"], grants=stats["system.dma_budget.grants"], deadline_lines=len(rows),
                   underflows=len(losses), on_time=categories["on_time"], grant_incomplete=categories["grant_incomplete"],
                   accept_incomplete=categories["accept_incomplete"], accepted_late=len(accepted_late),
                   first_underflow_tick=first_loss or "", accepted_last_late=count_field(accepted_late, "last_late"),
                   accepted_earlier_only_late=count_field(accepted_late, "earlier_only_late"),
                   accepted_last_and_earlier_late=count_field(accepted_late, "last_and_earlier_late"),
                   all_losses_any_late_due_overlap=count_field(losses, "any_late_due_overlap"),
                   all_losses_any_late_refreshing_overlap=count_field(losses, "any_late_refreshing_overlap"),
                   accepted_losses_any_late_due_overlap=count_field(accepted_late, "any_late_due_overlap"),
                   accepted_losses_any_late_refreshing_overlap=count_field(accepted_late, "any_late_refreshing_overlap"),
                   accepted_fragments_right_censored=count_field(rows, "right_censored_fragments"),
                   same_tick_ontime_responses=count_field(rows, "same_tick_ontime_responses"),
                   same_tick_late_responses=count_field(rows, "same_tick_late_responses"))
    summary.update(grant_incomplete_missing_total=sum(missing_grants),
                   grant_incomplete_missing_p50=missing_grants[math.ceil(.50*len(missing_grants))-1] if missing_grants else "",
                   grant_incomplete_missing_p95=missing_grants[math.ceil(.95*len(missing_grants))-1] if missing_grants else "",
                   grant_incomplete_missing_max=max(missing_grants) if missing_grants else "",
                   grant_incomplete_observed_late_due_overlap=count_field(short_grants, "any_late_due_overlap"),
                   grant_incomplete_observed_late_refreshing_overlap=count_field(short_grants, "any_late_refreshing_overlap"))
    for rank, state in states.items():
        window = [s for s in state if data["roi_start"] <= s.due.tick <= data["roi_end"]]
        summary.update({f"rank{rank}_due_in_roi": len(window), f"rank{rank}_refresh_started_from_roi_due": sum(s.start is not None for s in window),
                        f"rank{rank}_refresh_done_from_roi_due": sum(s.done is not None for s in window),
                        f"rank{rank}_open_at_roi_end": sum(s.done is None for s in state), f"rank{rank}_preroll_orphan_events": orphans[rank]})
    for prefix, group in (("ontime", [r for r in accepted if not r["underflow"]]), ("late", accepted_late)):
        summary.update({f"{prefix}_{name}": count_field(group, key) for name, key in
                        (("due_at_accept", "last_due_at_accept"), ("refreshing_at_accept", "last_refreshing_at_accept"),
                         ("due_after_accept", "last_due_after_accept_before_response"), ("last_censored", "last_right_censored"))})
        summary.update({f"{prefix}_last_response_{k}": v for k, v in distribution(group, "last_accept_to_response_ticks").items()})
        summary.update({f"{prefix}_margin_{k}": v for k, v in distribution(group, "last_accepted_margin_ticks").items() if k != "n"})
    return summary


def paired_margins(rows):
    old, guard = (rows[tag] for tag in ("slack", "guard1024"))
    records = []
    for a, b in zip(old, guard, strict=True):
        check(a["line"] == b["line"] and a["deadline_tick"] == b["deadline_tick"], "Same-budget runs disagree on raster clocks")
        matched = a["all_accepted"] and b["all_accepted"]
        delta = b["last_accepted_margin_ticks"]-a["last_accepted_margin_ticks"] if matched else ""
        records.append(dict(line=a["line"], deadline_tick=a["deadline_tick"], slack_category=a["category"], guard_category=b["category"],
                            slack_margin_ticks=a["last_accepted_margin_ticks"] if a["all_accepted"] else "",
                            guard_margin_ticks=b["last_accepted_margin_ticks"] if b["all_accepted"] else "", delta_margin_ticks=delta,
                            both_accepted=int(matched), higher_margin_band=int(bool(matched and
                                band(b["last_accepted_margin_ticks"]) > band(a["last_accepted_margin_ticks"]))),
                            original_underflow=a["underflow"], guard_underflow=b["underflow"]))
    summary = dict(same_track_lines=len(records), both_accepted=sum(r["both_accepted"] for r in records),
                   guard_wider_margin=sum(r["both_accepted"] and r["delta_margin_ticks"] > 0 for r in records),
                   guard_higher_margin_band=sum(r["higher_margin_band"] for r in records),
                   guard_completed_acceptance_after_old_incomplete=sum(not a["all_accepted"] and b["all_accepted"] for a, b in zip(old, guard, strict=True)),
                   guard_rescued_original_underflows=sum(r["original_underflow"] and not r["guard_underflow"] for r in records),
                   guard_rescued_original_underflows_with_earlier_accept=sum(r["original_underflow"] and not r["guard_underflow"] and
                       r["both_accepted"] and r["delta_margin_ticks"] > 0 for r in records))
    return records, summary


def audit(batch):
    manifest = {row["case"]: row for row in csv_rows(batch / "manifest.csv")}
    check(manifest.keys() == SOURCES.keys() and all(row["status"] == "complete" for row in manifest.values()), "Incomplete 17 ms replay")
    all_rows, summaries, strata, anchors, all_late = {}, [], [], [], []
    for case, (source, expected_loss) in SOURCES.items():
        path = Path(manifest[case]["run"])
        check(successful(path), f"Unsaved or incomplete simulation: {path}")
        data, counters = compare_run(path, source)
        states, orphans = refresh_intervals(path, data)
        idx = RefreshIndex(states, data["roi_end"])
        mapper = mapping(path)
        deadlines, fragments = screen_events(path)
        first_loss = archived_losses(source, deadlines, fragments)
        rows, detail = line_rows(case, path, data, deadlines, fragments, mapper, idx, counters)
        del fragments
        all_late.extend(detail)
        all_rows[case] = rows
        levels = stratify(case, rows)
        strata.extend(levels)
        summary = aggregate(case, path, source, expected_loss, data, states, orphans, first_loss, rows, levels)
        summaries.append(summary)
        atomic_csv(path / "display_lines.csv", rows)
        windows = [dict(rank=rank, due_tick=state.due.tick, due_sequence=state.due.sequence,
                        refreshing_tick=state.start.tick if state.start else "", refreshing_sequence=state.start.sequence if state.start else "",
                        done_tick=state.done.tick if state.done else "", done_sequence=state.done.sequence if state.done else "")
                   for rank, cycles in states.items() for state in cycles]
        atomic_csv(path / "refresh_intervals.csv", windows)
        if case == "slack":
            locations = [dict(ring_slot=i, offset=offset, address=f"{addr:#x}", rank=rank, bank=bank, row=row)
                         for i in range(mapper.ring) for offset in range(0, FRAGMENTS*FRAGMENT_BYTES, FRAGMENT_BYTES)
                         for addr, rank, bank, row in (mapper.address(i, offset),)]
            atomic_csv(batch / "display_address_map.csv", locations)
        if case in ANCHORS:
            index, rank, bank, observed_row, latency = ANCHORS[case]
            row = next(r for r in rows if r["line"] == index)
            check((row["last_rank"], row["last_bank"], row["last_row"], row["last_accept_to_response_ticks"]) == (rank, bank, observed_row, latency) and
                  row["last_due_at_accept"] == row["last_late"] == 1 and row["deadline_tick"] == first_loss,
                  f"Previously verified first-underflow anchor differs: {case}")
            anchors.append(row)
        print(f"{case}: {len(rows)} deadlines, {expected_loss} underflows, {summary['accepted_late']} fully accepted late", flush=True)
    margins, margin_summary = paired_margins(all_rows)
    check(len(strata) == 36, "Expected all six margins and two exposure categories for every run")
    atomic_csv(batch / "summary.csv", summaries)
    atomic_csv(batch / "strata.csv", strata)
    atomic_csv(batch / "anchors.csv", anchors)
    atomic_csv(batch / "late_fragments.csv", all_late)
    atomic_csv(batch / "same_track_guard_margins.csv", margins)
    atomic_csv(batch / "same_track_guard_summary.csv", [margin_summary])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    audit(parser.parse_args().batch.resolve())
