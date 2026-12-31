"""Join native gem5 DRAM logs to the precise DMA fragment and raster event."""

import argparse
import re
from collections import Counter
from pathlib import Path

from dram_forensics import TARGETS
from dram_forensics_metrics import complete_cases, prefix_audit
from media_boundary import atomic_csv
from media_crossover_report import configuration
from scale_metrics import check

STAMP = re.compile(r"^\s*(\d+): ([\w.\[\]-]+): (.*)$")
REGION = re.compile(r"^(?:STREAM|NPU)_DMA_REGION base=(\d+) bytes=(\d+) name=(\S+) requestor=(\d+)$", re.M)
REQUESTOR = re.compile(r"qos::MemCtrl::log(Request|Response) REQUESTOR (.*?) \[id (\d+)\] address (0x[0-9a-f]+) "
                       r"prio \d+ this requestor q packets \d+ - queue size (\d+) - requested entries (\d+)")
QUEUES = re.compile(r"Checking (READ|WRITE) queue \[\d+\] priority \[(\d+) elements\]")
SWITCH = re.compile(r"Switching to (writes|reads) after (\d+) (reads|writes) with (\d+) (reads|writes) waiting")


def read_native(path):
    events = []
    with path.open(encoding="utf-8") as log:
        for line in log:
            match = STAMP.match(line.rstrip())
            if match:
                tick, obj, message = match.groups()
                events.append((int(tick), obj, message))
    return events


def one(events, message, obj=None, start=0, end=2**64):
    pat = re.compile(message)
    candidates = [(i, tick, component, match) for i, (tick, component, text) in enumerate(events)
                  if start <= tick <= end and (obj is None or obj == component) and (match := pat.fullmatch(text))]
    check(len(candidates) == 1, f"Expected one event for {message}, got {len(candidates)}")
    return candidates[0]


def queue_data(events):
    access_rows, switches, checks = [], [], []
    active = None
    for index, (tick, obj, msg) in enumerate(events):
        if obj != "system.mem_ctrl":
            continue
        switch = SWITCH.fullmatch(msg)
        if switch:
            active = "READ" if switch[1] == "reads" else "WRITE"
            switches.append((index, tick, active))
            continue
        pending = QUEUES.fullmatch(msg)
        if pending:
            active = pending[1]
            checks.append((index, tick, active, int(pending[2])))
        qos = REQUESTOR.fullmatch(msg)
        if qos and qos[1] == "Response":
            access_rows.append(dict(index=index, tick=tick, direction=active, name=qos[2], requestor=int(qos[3]),
                                    addr=int(qos[4], 16), queue=int(qos[5])))
    return access_rows, switches, checks


def rank_refresh(events, rank, a, b):
    owner = f"system.mem_ctrl.dram.rank{rank}"
    windows = []
    due, start = None, None
    for tick, obj, msg in events:
        if obj != owner:
            continue
        if msg == "Refresh due":
            due, start = tick, None
        elif msg == "Refreshing":
            start = tick
        elif msg.startswith("Refresh done at ") and due is not None:
            if due < b and tick > a:
                windows.append((due, start, tick))
            due, start = None, None
    check(len(windows) <= 1, f"Multiple rank {rank} refreshes in one target queue interval")
    return windows[0] if windows else (None, None, None)


def source_groups(served, regions):
    counts = Counter()
    for row in served:
        region = regions.get(row["requestor"])
        if region:
            first, last, owner = region
            check(first <= row["addr"] < last, f"Requestor outside DMA region: {row}")
            source = owner.removeprefix("system.")
        elif row["name"].startswith("cpu"):
            source = "cpu"
        elif row["name"].startswith("l2"):
            source = "l2"
        else:
            source = f"other:{row['name']}"
        counts[row["direction"], source] += 1
    return counts


def elapsed(first, second):
    return (second - first) / 1000


def analyze(target, run):
    checked, stream, raster, tail = prefix_audit(run, target)
    log = (run / "simulation.log").read_text(encoding="utf-8")
    regions = {int(rid): (int(base), int(base) + int(size), owner) for base, size, owner, rid in REGION.findall(log)}
    check(len(regions) == 4, f"Expected four DMA regions: {run}")
    rid, region = next((rid, r) for rid, r in regions.items() if r[2] == "system.stream1")
    cfg = configuration(run)
    fmt = cfg["system.stream1"]
    line_bytes = fmt.getint("width") * fmt.getint("pixel_bytes")
    stride = (line_bytes + 63) // 64 * 64
    ring = fmt.getint("ring_lines")
    addr = region[0] + target.line % ring * stride + 5696
    check(region[1] - region[0] >= ring * stride and addr + 64 <= region[1], f"Bad Display mapping: {run}")
    ahex = f"{addr:x}"
    bus = "system.membus"
    ctrl = "system.mem_ctrl"
    dram = ctrl + ".dram"
    events = read_native(run / "dram.debug")
    first, last = tail["accept"], tail["response"]
    req_index, req, _, _ = one(events, rf"recvTimingReq: request ReadReq addr 0x{ahex} size 64", ctrl, first, last)
    q_index, enqueue, _, _ = one(events, "Adding to read queue", ctrl, req, req)
    qo_index, _, _, queued = one(events, rf"qos::MemCtrl::logRequest REQUESTOR (.*?) \[id (\d+)\] address 0x{ahex} "
                                         r"prio \d+ this requestor q packets \d+ - queue size (\d+) - requested entries (\d+)",
                                ctrl, enqueue, enqueue)
    check(req_index < q_index < qo_index and req == first == enqueue and int(queued[2]) == rid and int(queued[4]) == 1,
          f"Request not matched to one queued Display fragment: {run}")
    rx_index, _, _, rx_decoded = one(events, rf"Address: 0x{ahex} Rank (\d+) Bank (\d+) Row (\d+)", dram, req, req)
    sel_index, selected, _, select = one(events, rf"Timing access to addr 0x{ahex}, rank/bank/row (\d+) (\d+) (\d+)",
                                         dram, enqueue, last)
    rank, bank, row = map(int, select.groups())
    check(rx_index < q_index and select.groups() == rx_decoded.groups(), f"Enqueue/selection address mismatch: {run}")
    ready_index, _, _, ready_match = one(events, rf"Access to 0x{ahex}, ready at (\d+) next burst at (\d+)\.",
                                          ctrl, selected, selected)
    command_index, _, _, command = one(events, rf"Command for 0x{ahex}, issued at (\d+)\.", ctrl, selected, selected)
    schedule_index, _, _, schedule = one(events, r"Schedule RD/WR burst at tick (\d+)", dram, selected, selected)
    column, ready = int(command[1]), int(ready_match[1])
    check(sel_index < schedule_index < ready_index < command_index and column == int(schedule[1]) and column >= selected,
          f"Reservation sequence mismatch: {run}")
    for _, obj, msg in events[req_index:command_index]:
        check(obj != ctrl or not re.fullmatch(rf"Read to addr 0x{ahex} with size \d+ serviced by write queue", msg),
              f"Target was forwarded by write queue: {run}")
    _, pop, _, _ = one(events, rf"Responding to Address 0x{ahex}\.\.", ctrl, ready, last)
    mc_q_index, _, _, mc_q = one(events, rf"schedSendTiming for ReadResp address {ahex} size 64 when (\d+) ord: \d+",
                                   ctrl + ".port-RespPacketQueue", pop, pop)
    bus_i, xbar, _, _ = one(events, rf"recvTimingResp: src .* packet ReadResp \[{ahex}:[0-9a-f]+\] UC", bus, pop, last)
    xbar_qs = [(i, re.fullmatch(rf"schedSendTiming for ReadResp address {ahex} size 64 when (\d+) ord: \d+", msg))
               for i, (tick, obj, msg) in enumerate(events) if tick == xbar and obj.startswith(bus + ".cpu_side_port[")]
    xbar_qs = [(i, m) for i, m in xbar_qs if m]
    check(len(xbar_qs) == 1 and int(xbar_qs[0][1][1]) == last and mc_q_index < bus_i < xbar_qs[0][0],
          f"Response route did not reach the recorded callback: {run}")
    check(pop == ready and int(mc_q[1]) <= xbar <= last, f"Unexplained response timing: {run}")

    served, switches, depths = queue_data(events)
    chosen = [event for event in served if event["tick"] == selected and event["addr"] == addr]
    check(len(chosen) == 1 and chosen[0]["requestor"] == rid and chosen[0]["direction"] == "READ", f"Wrong selected burst: {run}")
    depth = [d for d in depths if d[0] < sel_index and d[1] == selected and d[2] == "READ"][-1][3]
    intervening = [event for event in served if qo_index < event["index"] < chosen[0]["index"]]
    sources = source_groups(intervening, regions)
    due, refresh_start, refresh_end = rank_refresh(events, rank, enqueue, selected)
    refresh_overlap = max(0, min(selected, refresh_end) - max(enqueue, due)) if due is not None else 0
    next_due = next((tick for tick, obj, msg in events if tick > last and obj == f"{dram}.rank{rank}" and
                     msg == "Refresh due"), None)
    act = any("Activate bank " in msg for _, obj, msg in events[sel_index:schedule_index] if obj == dram)
    ticks = (first, enqueue, selected, column, ready, pop, xbar, last)
    parts = [elapsed(a, b) for a, b in zip(ticks, ticks[1:])]
    check(all(part >= 0 for part in parts) and abs(sum(parts) - elapsed(first, last)) < 1e-9, "Latency decomposition mismatch")

    row_summary = dict(case=target.name, line=target.line, addr=hex(addr), requestor=rid, deadline_tick=target.deadline,
                       grant_tick=tail["grant"], accept_tick=first, enqueue_tick=enqueue, select_tick=selected,
                       column_reserved_tick=column, ready_tick=ready, controller_pop_tick=pop, xbar_resp_tick=xbar,
                       callback_tick=last, rt_bytes=int(raster["received"]),
                       grant_to_accept_ns=elapsed(tail["grant"], first),
                       accept_to_enqueue_ns=parts[0], queue_ns=parts[1], select_to_reserved_column_ns=parts[2],
                       column_to_ready_ns=parts[3], ready_to_pop_ns=parts[4], pop_to_xbar_ns=parts[5],
                       xbar_to_callback_ns=parts[6], accept_to_callback_ns=elapsed(first, last),
                       deadline_margin_ns=elapsed(last, target.deadline), rank=rank, bank=bank, row=row,
                       row_hit=int(not act), intervals=target.intervals, matched_counter_fields=checked)
    earlier_states = [(i, mode) for i, _, mode, *_ in (*switches, *depths) if i < qo_index]
    detail = dict(case=target.name, physical_base=hex(region[0]), stride=stride, ring_slot=target.line % ring,
                  read_queue_before_enqueue=int(queued[3]), read_queue_at_selection=depth,
                  rank_refresh_due=due, rank_refresh_start=refresh_start, rank_refresh_done=refresh_end,
                  rank_refresh_due_to_done_overlap_ns=refresh_overlap / 1000,
                  next_rank_refresh_due_after_callback=next_due,
                  read_selections_ahead=sum(event["direction"] == "READ" for event in intervening),
                  write_selections_ahead=sum(event["direction"] == "WRITE" for event in intervening),
                  reads_by_requestor="|".join(f"{key}:{n}" for (kind, key), n in sorted(sources.items()) if kind == "READ"),
                  writes_by_requestor="|".join(f"{key}:{n}" for (kind, key), n in sorted(sources.items()) if kind == "WRITE"),
                  switches_while_queued="|".join(f"{tick}:{mode}" for _, tick, mode in switches if enqueue <= tick <= selected),
                  initial_direction=max(earlier_states, default=(-1, "unknown"))[1],
                  ctrl_response_due_tick=int(mc_q[1]), ctrl_response_due_to_xbar_ns=elapsed(int(mc_q[1]), xbar))
    evidence_indices = {*range(sel_index, chosen[0]["index"] + 1), req_index, rx_index, q_index, qo_index, mc_q_index, bus_i, xbar_qs[0][0]}
    evidence_indices.update(event["index"] for event in intervening)
    for i, (tick, obj, msg) in enumerate(events):
        rank_event = obj == f"{dram}.rank{rank}" and (
            tick == next_due or due is not None and due <= tick <= refresh_end
            and (msg in ("Refresh due", "Refreshing") or msg.startswith("Refresh done")))
        target_bus = obj == bus and msg.startswith(("recvTimingReq:", "recvTimingResp:")) and f"[{ahex}:" in msg
        if (msg == f"Responding to Address 0x{ahex}.." or rank_event or target_bus or
            obj == ctrl and enqueue <= tick <= selected and SWITCH.fullmatch(msg)):
            evidence_indices.add(i)
    evidence = [f"{events[i][0]}: {events[i][1]}: {events[i][2]}" for i in sorted(evidence_indices)]
    for event in stream:
        if event["event"] in ("underflow", "consume") or event["offset"] == "5696":
            evidence.append(f"STREAM_LINE source=system.stream1 line={target.line} " +
                            " ".join(f"{key}={value}" for key, value in event.items() if key not in ("source", "line")))
    return row_summary, detail, "\n".join(evidence)


def audit(batch):
    manifest = complete_cases(batch, "trace")
    summaries, details, excerpts = [], [], []
    for target in TARGETS:
        summary, detail, evidence = analyze(target, manifest[target.name])
        summaries.append(summary)
        details.append(detail)
        excerpts.append(f"[{target.name}]\n{evidence}")
        print(f"{target.name}: {summary['accept_to_callback_ns']} ns, {summary['queue_ns']} ns in controller read queue", flush=True)
    atomic_csv(batch / "dram_path.csv", summaries)
    atomic_csv(batch / "dram_context.csv", details)
    (batch / "dram_evidence.txt").write_text("\n\n".join(excerpts) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("batch", type=Path)
    audit(parser.parse_args().batch.resolve())
