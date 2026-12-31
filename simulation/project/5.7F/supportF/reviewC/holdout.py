'''Independent review of held-out workload and gate choices from recorded events.'''

from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from fractions import Fraction
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import traceback

import activity_audit as activity
import audit57 as legacy
import audit57b as development
import raw_counters as raw
from raw_counters import check, load, STEP, US


ROOT = Path(__file__).absolute().parent.parent
OLD = ROOT.parent / '5.7B'
legacy.ROOT = development.ROOT = OLD
ROLES = ('U', 'F40', 'P40', 'P12', 'Boost', 'Joint')
MODES = {'U': 'cpu-only', 'F40': 'fixed40', 'P40': 'p40',
         'P12': 'p1240', 'Boost': 'boost40', 'Joint': 'joint40'}
PROGRAM_KIND = {
    'I0': 'chase', 'J0': 'chase', 'I32': 'chase', 'I40': 'chase', 'I48': 'chase',
    'V2': 'stream', 'V3': 'stream', 'D200': 'dynamic', 'D800': 'dynamic',
    'D375': 'dynamic', 'R375': 'dynamic',
}
FOREST = {'H0': {0: 1024}, 'H1': {1: 1024}, 'SP': dict.fromkeys(range(8), 128)}
DYNAMIC = {'D200': (200, 200, False), 'D800': (800, 800, False),
           'D375': (375, 175, False), 'R375': (375, 175, True)}
MUL_PER_READ = {'I0': 0, 'J0': 0, 'I32': 8, 'I40': 10, 'I48': 12}
SEEDS = {'e': 0x69da093c113d3b59, 'i': 0x69da093c113d3b61, 'j': 0x69da093c113d3b97}


def plan_groups():
    groups = defaultdict(dict)
    seen = set()
    plan = legacy.csvrows(ROOT / 'cases.csv')
    check(plan, 'no frozen validation cases')
    for row in plan:
        case, input_id, role = [row[k] for k in ('case', 'input', 'role')]
        check(case == input_id + '-' + role and role in ROLES and case not in seen
              and row['mode'] == MODES[role] and row['base_case'] == input_id + '-U',
              case, 'frozen role and case association')
        check(row['epoch_ms'] == '30' and row['window_us'] == '40000'
              and row['program'] in PROGRAM_KIND and int(row['hz']) in (75, 90),
              case, 'frozen window and firmware')
        program = row['program']
        seed = program[0].lower() if program in MUL_PER_READ else 'e'
        check(row['seed'] == seed and int(row['seed_hex'], 0) == SEEDS[seed],
              case, 'recorded seed agrees with the registered firmware initializer')
        if program in DYNAMIC:
            period, first, stream_first = DYNAMIC[program]
            check((int(row['cpu0_stage_us']), int(row['cpu0_first_us']), row['cpu0_initial']) ==
                  (period, first, 'stream' if stream_first else 'compute'),
                  case, 'input schedule agrees with fixed independent markers')
        seen.add(case)
        groups[input_id][role] = row
    for input_id, plans in groups.items():
        check(set(plans) == set(ROLES), input_id, 'all six roles required')
        keys = ('program', 'bank', 'layout', 'cpu2_program', 'first1_us', 'first3_us', 'hz', 'seed')
        check(len({tuple(row[key] for key in keys) for row in plans.values()}) == 1,
              input_id, 'inconsistent role parameters')
    return groups


def verify_frozen():
    receipts = []
    for manifest_name in ('validation.sha256', 'regression.sha256'):
        manifest = ROOT / manifest_name
        for row in manifest.read_text(encoding='utf-8').splitlines():
            observed = re.fullmatch(r'([0-9a-f]{64}) [ *](.+)', row)
            check(observed, manifest, 'unexpected validation receipt format')
            expected, name = observed.groups()
            path = (ROOT / name).resolve()
            check(path.is_relative_to(ROOT.resolve()) and legacy.sha(path) == expected,
                  name, 'frozen validation hash')
            receipts.append(dict(manifest=manifest_name, file=name, sha256=expected))
    check({'cases.csv', 'planned.jsonl', 'system_activity_c.py', 'system_direction_c.py',
           'activity_control.py', 'activity_driver.py'} <= {row['file'] for row in receipts},
          'freeze receipt omits required configuration, simulation definitions or full matrix')
    check(all(legacy.sha(ROOT / name) == legacy.sha(OLD / name)
              for name in ('activity_control.py', 'activity_driver.py', 'bank_control.py', 'direction_driver.py')),
          '5.7B decision and q-gate drivers are byte-for-byte frozen')
    check(legacy.sha(ROOT / 'upstream/calibration.csv') == legacy.CAL, 'independent frozen L1D calibration bytes')
    seal = load(ROOT / 'sealed.json')
    check(all(seal[key] == legacy.sha(ROOT / name) for key, name in
              (('validation', 'validation.sha256'), ('plan', 'planned.jsonl'), ('cases', 'cases.csv'))),
          'frozen seal identity')
    with (ROOT / 'order.jsonl').open(encoding='utf-8') as source:
        order = [json.loads(line) for line in source]
    check(order[seal['seq']-1] == seal and [r['seq'] for r in order] == list(range(1,len(order)+1)),
          'event sequence accounts for seal')
    check(all(seal['seq'] < r['seq'] for r in order if r['stage'] == 'holdout' and r['event'] == 'dispatch'),
          'holdout dispatch must follow the freeze in the local sequence')
    return receipts


def chain_order(seed):
    order = list(range(65536))
    modulus = 1 << 64
    for i in reversed(range(1, len(order))):
        seed = ((seed << 13) ^ seed) % modulus
        seed ^= seed >> 7
        seed = ((seed << 17) ^ seed) % modulus
        j = seed % (i + 1)
        order[j], order[i] = order[i], order[j]
    return order


def audit_chain():
    # Read the recorded execution of guest RV64IM initialization and implement its permutation
    # independently. This tests logically accessed indices, not DRAM address or latency.
    path = ROOT / 'firmwareC'
    executions = {row['seed']: row for row in legacy.csvrows(path / 'order_checks.csv')}
    check(set(executions) == set(SEEDS), 'seed execution coverage')
    result = []
    starts = []
    for seed, value in SEEDS.items():
        row = executions[seed]
        observed = (path / f'order_{seed}.u32le').read_bytes()
        first = (path / f'first256_{seed}.u32le').read_bytes()
        permutation = chain_order(value)
        expected = struct.pack('<65536I', *permutation)
        check(int(row['seed_hex'], 0) == value and row['match'] == row['ring_closure'] == '1'
              and observed == expected and first == expected[:1024]
              and sha256(observed).hexdigest() == row['order_sha256']
              and sha256(first).hexdigest() == row['first256_sha256'],
              seed, 'independent permutation against RV64IM-run chain fingerprint')
        result.append(row)
        starts.append(row['order_sha256'])
    check(len(set(starts)) == len(SEEDS), 'holdout orders must be genuinely different')
    return result


@lru_cache(maxsize=1)
def fingerprints():
    records = load(ROOT / 'firmwareC' / 'manifest.json')
    check({row['name'] for row in records} == set(PROGRAM_KIND), 'all frozen guest binaries required')
    result = {}
    for row in records:
        name = row['name']
        elf = ROOT / 'firmwareC' / name
        src = elf.with_suffix('.S')
        check(legacy.sha(elf) == row['sha256'] and legacy.sha(src) == row['source_sha256']
              and elf.stat().st_size == int(row['bytes']) and row['kind'] == PROGRAM_KIND[name],
              name, 'frozen ELF and source evidence')
        check(row['node_count'] == 65536 and row['node_bytes'] == 64
              and int(row['nodes_va'], 0) == 0x60000000, name, 'pointer working set')
        check(sha256(elf.read_bytes()[0xe8:0x1dc]).hexdigest() == row['common_init_sha256'],
              name, 'emulated shared initialization bytes')
        result[name] = row['sha256']
    return result


@lru_cache(maxsize=1)
def planned_commands():
    with (ROOT / 'planned.jsonl').open(encoding='utf-8') as source:
        commands = [json.loads(line) for line in source]
    plan = {r['case']: r['argv'] for r in commands}
    check(len(plan) == len(commands), 'duplicate frozen command identity')
    return plan


def check_launch(directory, plan):
    case = plan['case']
    args, opts = raw.read_launch(directory)
    meta = load(directory / 'run.json')
    launched = load(directory / 'launch.json')
    for filename in ('status.json', 'receipt.json'):
        receipt = load(directory / filename)
        check(receipt['case'] == case and receipt['attempt'] == directory.name and receipt['exit'] == 0
              and receipt['argv'] == args and receipt['started'] <= receipt['ended'],
              case, 'immutable actual launch evidence', filename)
    check(Path(launched['cwd']) == Path(opts['outdir']) and
          Path(opts['outdir']).parts[-4:] == directory.parts[-4:],
          case, 'actual output directory identity')
    expected_argv = planned_commands()[case]
    check(args[:1] == expected_argv[:1] and args[2:] == expected_argv[2:],
          case, 'actual argv differs from the command frozen before validation except the outdir')
    check(legacy.sha(Path(args[0])) == legacy.SIM, case, 'actual gem5 fingerprint')
    role = plan['role']
    activity_role = role in development.NEW_MODES
    invoked = 'system_activity_c.py' if activity_role else 'system_direction_c.py'
    check(Path(args[2]).name == invoked and legacy.sha(Path(args[2])) ==
          legacy.sha(directory / 'system_used.py') == legacy.sha(ROOT / invoked), case, 'actual configuration')
    first1, first3, hz = (int(plan[key]) for key in ('first1_us', 'first3_us', 'hz'))
    check((int(opts['dynamic-phase-us']), int(opts['blind-first-cpu3-us']), int(opts['stream-fps'])) ==
          (500, first3, hz), case, 'effective background workload phases and video frequency')
    period = int(opts['budget-period'])
    direction = MODES[role] if role in ('P40', 'P12', 'Boost', 'Joint') else None
    check(period == (24 if role == 'U' else 40) and opts.get('direction-mode') == meta['online_mode'] == direction
          and int(meta['block_us']) == 4 and not meta['replay_periods'] and not opts.get('pm-windows'),
          case, 'no private feedback or replay')
    check(opts['layout'] == plan['layout'] == meta['mapping_layout'], case, 'effective mapping layout')
    if activity_role:
        check(meta['block_us_is_template_only'] is True, case, 'template width does not fix realized actions')
    fw = fingerprints()
    p2 = plan['cpu2_program']
    check(bool(opts.get('map-core2')) == (p2 != 'pointer-O'), case, 'physical mapping option for second guest')
    elf = [fw[plan['program']], legacy.STREAM, raw.POINTER_O if p2 == 'pointer-O' else fw[p2], legacy.STREAM]
    check(all(Path(name).is_file() for name in meta['binaries']), case, 'invoked ELF unavailable')
    raw.hardware(directory, meta, opts, role == 'U', end=legacy.END, expected_elf=elf)
    clocks = raw.clocks(directory, 500, first3, end=legacy.END, first1=first1)
    schema = load(directory / 'probe_schema.json')
    check((schema['unit'], schema['interval'], schema['startup_tick']) == ('ps', '(begin,end]', legacy.START),
          case, 'event-post sample boundaries')
    return meta, period, schema, clocks, elf, hz


def page_bank(page):
    return (page >> 13) % 16


def check_mapping(directory, plan):
    m = load(directory / 'mapping.json')
    case = plan['case']
    cpu = m['cpu_pages']
    twin = m.get('cpu2_pages', [])
    npu = m['npu_pages']
    check(m['layout'] == plan['layout'] and m['cached'] and m['cpu_va'] == 0x60000000,
          case, 'CPU0 requested mapping')
    check(len(cpu) == 1024 and len(npu) == 2 and all(len(x) == 17 for x in npu), case, 'page counts')
    check(len(twin) == (0 if plan['cpu2_program'] == 'pointer-O' else 1024), case, 'CPU2 page count')
    all_pages = cpu + twin + npu[0] + npu[1]
    check(len(all_pages) == len(set(all_pages)) and all(pa % 4096 == 0 and 0 <= pa < 2**29 for pa in all_pages),
          case, 'physical page overlap, alignment or range')
    check({page_bank(p) for p in npu[0]} == {0} and {page_bank(p) for p in npu[1]} == {1},
          case, 'NPU physical pages decoded')
    banks = Counter(map(page_bank, cpu))
    bank = plan['bank']
    check(bank in FOREST and banks == FOREST[bank], case, 'CPU0 physical pages decoded', banks, bank)
    def hash_pages(pages):
        return sha256(struct.pack(f'<{len(pages)}Q', *pages)).hexdigest()
    check(hash_pages(cpu) == m['cpu_map_sha256'], case, 'CPU0 page table evidence')
    start = (m['pool_base'] + 131071) & -131072
    node_start = (m['pool_base'] + 2048 * 4096 + 131071) & -131072
    def pages_for(bank):
        return [node_start + 131072 * (i // 2) + 8192 * (i // 2 % 8 if bank == 'SP' else int(bank[-1]))
                + 4096 * (i % 2) for i in range(1024)]
    check(m['pool_pages'] == 20480 and m['npu_pool_pages'] == 2048 and cpu == pages_for(bank)
          and npu == [[start + 131072 * j for j in range(17)],
                      [start + 131072 * (17 + j) + 12288 for j in range(17)]],
          case, 'full pinned NPU and CPU0 VA-to-PA mapping')
    occupied_rows = [{(page_bank(p), p >> 17) for p in pages} for pages in (cpu,twin,*npu)]
    check(all(not lhs & rhs for i, lhs in enumerate(occupied_rows) for rhs in occupied_rows[i+1:]),
          case, 'CPU/NPU physical rank-bank-row isolation')
    if twin:
        limit = m['pool_base'] + m['pool_pages'] * 4096
        npu_limit = m['pool_base'] + m['npu_pool_pages'] * 4096
        check(m['cpu2_cached'] and m['cpu2_va'] == m['cpu_va'] and
              hash_pages(twin) == m['cpu2_map_sha256'] and
              all(page_bank(pa) == 1 and npu_limit <= pa < limit for pa in twin)
              and [p >> 17 for p in cpu] == [p >> 17 for p in twin] and twin == pages_for('H1'),
              case, 'CPU2 cacheable explicit page mapping, separate bank and comparable rows')
        check_regions(directory, twin)
    return m


def check_regions(directory, pages):
    with raw.raw(directory, 'simulation.log') as stream:
        log = stream.read().decode('utf-8', errors='replace')
    sections = [(int(base), int(size)) for base, size in re.findall(
        r'(?:NPU|STREAM)_DMA_REGION base=(\d+) bytes=(\d+)', log)]
    check(len(sections) == 4 and all(not lo <= pa < lo + size for lo, size in sections for pa in pages),
          directory, 'CPU2 map does not intersect simulator startup reservations')


def native_work(directory, plan, native, rows, clocks):
    program = plan['program']
    case = plan['case']
    marks = []
    if program in DYNAMIC:
        every, first, stream_first = DYNAMIC[program]
        theoretical = [0, *range(first, 40_000, every)]
        observed = legacy.csvrows(directory / 'cpu0_phase.tsv', '\t')
        check(len(observed) == len(theoretical), case, 'actual CPU0 phase marker coverage')
        for idx, (marker, expected_us) in enumerate(zip(observed, theoretical, strict=True)):
            target, actual = (int(marker[k]) for k in ('target_tick', 'actual_tick'))
            state = 'stream' if (idx + stream_first) % 2 else 'compute'
            check((int(marker['index']), target, marker['state']) == (idx, legacy.START + expected_us * US, state)
                  and target <= actual < target + min(first, every) * US and actual % 1000 == 0
                  and (not marks or marks[-1][0] < actual),
                  case, 'CPU0 real marker and scheduled phase', idx, marker)
            marks.append((actual, state))
        check({m[1] for m in marks} == {'compute', 'stream'}, case, 'both CPU0 phases must execute')
    else:
        check(not (directory / 'cpu0_phase.tsv').exists()
              or not legacy.csvrows(directory / 'cpu0_phase.tsv', '\t'), case, 'unexpected dynamic marker')
    totals = Counter()
    for row in rows:
        j = row['slice']
        old, new = native.get((j-1)*STEP, {}), native[j*STEP]
        for cpu, guest in ((0, program), (2, plan['cpu2_program'])):
            prefix = f'system.cpu{cpu}.commitStats0.committedInstType::'
            rd, wr, mul, total, alu = [raw.dvalue(old, new, prefix + k)
                                      for k in ('MemRead', 'MemWrite', 'IntMult', 'total', 'IntAlu')]
            check(min(rd, wr, mul) >= 0 and total == row[f'cpu{cpu}_inst'], case, j, cpu,
                  'native committed instruction types')
            state = 'chase' if guest in MUL_PER_READ or guest == 'pointer-O' else 'stream'
            if state == 'chase':
                n = MUL_PER_READ.get(guest, 0)
                size = 3 + 4*n
                check(rd > 0 and wr == 0 and abs(mul - n*rd) <= n and abs(total-rd*size) < size,
                      case, j, cpu, 'explicit dependency loop work', rd, wr, mul, total)
            elif guest in DYNAMIC:
                # A read-first guest still executes register work while waiting for its initial marker.
                state = 'compute'
                for tick, next_state in marks:
                    if tick <= row['begin_tick']:
                        state = next_state
                    elif tick <= row['end_tick'] and next_state != state:
                        state = 'mixed'
                        break
                check(abs(rd-wr) <= 1, case, j, 'CPU0 load/store balance', rd, wr)
            else:
                check(abs(rd-wr) <= 1, case, j, cpu, 'sequential in-place committed updates', rd, wr)
            if state == 'compute':
                check(rd == wr == 0 and mul > 0, case, j, cpu, 'register phase committed instructions')
            elif state == 'stream':
                check(rd > 0 and wr > 0 and mul == 0, case, j, cpu, 'stream phase committed instructions')
            row.update({f'cpu{cpu}_commit_read': rd, f'cpu{cpu}_commit_write': wr,
                        f'cpu{cpu}_commit_mul': mul, f'cpu{cpu}_commit_alu': alu,
                        f'cpu{cpu}_commit_total': total, f'cpu{cpu}_phase': state})
            totals[f'cpu{cpu}_{state}_windows'] += 1
        for cpu in (1, 3):
            row[f'cpu{cpu}_state'] = legacy.state_at(j, [v for _, v in clocks[cpu]])
    return dict(totals, cpu0_marks=len(marks))


def inspect(directory, plan):
    case, role = (plan[key] for key in ('case', 'role'))
    meta, period, schema, clocks, elf, hz = check_launch(directory, plan)
    mapping = check_mapping(directory, plan)
    points, fine, probe = raw.probes(directory, schema, legacy.END)
    check(all(len(p.get('request_state', ())) == 2 for p in points),
          case, 'both devices require complete request-state end samples')
    native, stats = raw.stats(directory, schema, legacy.END, work_cpus=(0, 2))
    raw.segments(points, native, hz, role == 'U')
    endpoints = raw.endpoints(directory, points, native, schema, legacy.END)
    proof = raw.receipt(directory, stats, probe)
    vectors = legacy.vector_increments(points)
    mapped, other = legacy.verify_binary_service(directory, mapping, vectors)
    for j, row in enumerate(vectors, 1):
        for i in range(2):
            check(sum(row[i+4]) == row[i+4][i], case, j, 'NPU services confined to actual mapped regions')
    if mapping.get('cpu2_pages'):
        scheduled, mapped_cpu2 = sum(sum(w[2]) for w in vectors), sum(w[2][1] for w in vectors)
        check(scheduled > 0 and 100*mapped_cpu2 >= 99*scheduled,
              case, 'CPU2 scheduled service outside mapped bank', scheduled, mapped_cpu2)
    if role == 'U':
        check(all(not p['gate']['slots'] and not any(dev['new'] for dev in p['npu']+p['stream']) for p in points),
              case, 'U issued a DMA request')
    width_variant = role in development.NEW_MODES
    rows = legacy.decisions(directory, role, points, vectors, period, verify_logs=not width_variant)
    if width_variant:
        activity.check_decisions(directory, plan['mode'], points, rows)
        gates, blocks = activity.reconstruct_gate(directory, schema, fine, rows, period)
    else:
        gates, blocks = legacy.check_gate(directory, role, period, schema, fine, rows)
    first_blocks = {t//100+1: raw.fields(schema['gate'], after)
                    for t, _, after in legacy.readlog(directory, 'first_block')}
    check(len(first_blocks) == blocks, case, 'blocked-window witness accounting')
    for row, begin, end in zip(rows, points[:-1], points[1:], strict=True):
        row['isp_loss'] = raw.dvalue(begin['stream'][0], end['stream'][0], 'overflow')
        row['display_loss'] = raw.dvalue(begin['stream'][1], end['stream'][1], 'underflow')
        witness = first_blocks.get(row['slice'])
        row['first_block_tick'] = witness['tick'] if witness else ''
        row['first_block_npu'] = witness['mask'].bit_length()-1 if witness else ''
    for i, ep in enumerate(endpoints):
        check(sum(row[f'npu{i}_tiles'] for row in rows) == ep['tiles'], case, 'NPU end-to-end completed tiles', i)
    if role == 'U':
        check(all(not ep['tiles'] and not ep['max_gap_ps'] for ep in endpoints),
              case, 'inactive NPU endpoint must retain zero native completions and gap counter')
    else:
        development.check_gap(directory, rows, endpoints)
    work = native_work(directory, plan, native, rows, clocks)
    signature = dict(case=case, attempt=directory.name, run=directory.relative_to(ROOT).as_posix(), probe_points=len(points),
                     fine_points=len(fine), native_windows=len(native), native_sha256=legacy.native_digest(native),
                     stats_bytes=stats[0], stats_sha256=stats[1], probe_sha256=probe[1],
                     command_sha256=proof['command.txt'][1], mapping_sha256=proof['mapping.json'][1],
                     simulator_sha256=legacy.SIM, gates=gates, blocks=blocks, receipt_fields=len(proof),
                     cpu0_elf=elf[0], cpu2_elf=elf[2], cpu0_mapped_reads=mapped, cpu0_other_reads=other, **work)
    # Pair the programs, the entire page map and scheduled transitions exactly. Actual marker jitter
    # remains in the audit data and can differ due to the intervention or a DMA-free U.
    pairing = (mapping, elf, meta['workbegin_ticks'], [[t for t, _ in clocks[i]] for i in (1, 3)],
               meta['roi_start'], meta['roi_end'])
    return dict(rows=rows, proof=proof, signature=signature, pairing=pairing, endpoints=endpoints, clocks=clocks)


def score_role(plan, current, base, fixed):
    case, role = (plan[k] for k in ('case', 'role'))
    if role not in ('U', 'F40'):
        for left, right in zip(fixed['rows'][:5], current['rows'][:5], strict=True):
            opaque = {k: right[k] for k in left if k in right}
            check(left == opaque, case, 'pre-decision closed/open counters differ', left['slice'],
                  [k for k in left if left[k] != opaque.get(k)])
    summary, windows = legacy.score(current, base)
    development.extend_scores(summary, windows, role)
    summary.update({k: plan[k] for k in ('input', 'program', 'cpu2_program', 'bank', 'hz', 'seed', 'mode', 'kind')})
    summary.update(max_probe_lag_ps=max(a-t for values in current['clocks'].values() for t,a in values))
    width_dwell = [0, 0]
    for j, row in enumerate(windows):
        for cell in range(5):
            width_dwell[(j * 5 + cell) % 2] += row['width']
    summary.update(mask0_us=width_dwell[0], mask1_us=width_dwell[1])
    for i in range(4):
        summary[f'low{i}'] = sum(bool(w['mask'] & 1 << i) for w in windows)
    for source, native_key in (('isp', 'stream0'), ('display', 'stream1')):
        summary[source+'_due'] = sum(w[native_key+'.rasterLines'] for w in windows)
        summary[source+'_delivered'] = sum(w[native_key+'.deliveredLines'] for w in windows)
    for i, endpoint in enumerate(current['endpoints']):
        for k, value in endpoint.items():
            summary[f'npu{i}_{k}'] = value
        summary[f'npu{i}_observed_gap_ps'] = '' if role == 'U' else endpoint['max_gap_ps']
    rows = []
    final = Counter()
    for j, w in enumerate(windows, 1):
        if not 5 <= j < 400:
            continue
        matched = sum(1 << i for i in range(4) if any(
            w[f'R{i}{n}'] != 'NA' and Fraction(w[f'R{i}{n}']) > Fraction(17, 20) for n in (0, 1)))
        recent = [[w[f'cpu{i}_{k}'] for k in ('reads', 'targets', 'inst')] for i in range(4)]
        quiet, dense, _ = activity.action(plan['mode'], matched, recent, w['P'] != 'NA', w['width'])
        final.update(matched_windows=int(bool(matched)), multicore_windows=int(matched.bit_count() > 1),
                     cpu0_cpu2_windows=int(matched & 5 == 5), quiet_dense_together=int(bool(quiet and dense)))
        rows.append(dict(case=case, slice=j, matched=matched, quiet=quiet, dense=dense, p=w['P'],
                         width=w['width'], next_width=windows[j]['width']))
    summary.update(final)
    return summary, windows, rows


def process_group(arg):
    input_id, plans, selected, output = arg
    picked = [r for r in ROLES if plans[r]['case'] in selected]
    baseline, fixed = None, None
    outcomes = []
    errors = []
    group_path = output / input_id
    group_path.mkdir(exist_ok=False)
    for role in ROLES:
        plan = plans[role]
        case = plan['case']
        if role not in picked and (role not in ('U','F40') or role == 'F40' and picked == ['U']):
            continue
        try:
            found = legacy.findrun(ROOT, case)
            check(found, case, 'no verified archive for selected case')
            current = inspect(found, plan)
            if role == 'U':
                baseline = current
            elif role == 'F40':
                fixed = current
            check(baseline is not None, case, 'matching independent U is required')
            if role not in ('U','F40'):
                check(fixed is not None, case, 'matching independent F40 is required')
            summary, windows, decisions = score_role(plan, current, baseline, fixed)
            if role in picked:
                target = group_path / role
                target.mkdir(exist_ok=False)
                legacy.dump(target, 'windows.csv.gz', windows)
                legacy.dump(target, 'audited_decisions.csv', decisions)
                (target / 'raw_files.json').write_text(json.dumps(current['proof'], indent=2)+'\n', encoding='utf-8')
                outcomes.append((summary, current['signature']))
            print(case, 'audited', flush=True)
        except Exception:
            exc = traceback.format_exc()
            errors.append(dict(case=case, error=exc))
            print(case, exc, flush=True)
    return outcomes, errors


def run_holdout(args, out):
    groups = plan_groups()
    legacy.dump(out, 'freeze_verified.csv', verify_frozen())
    legacy.dump(out, 'firmware_chain_verified.csv', audit_chain())
    cases = {row['case'] for plans in groups.values() for row in plans.values()}
    check(not args.input or set(args.input) <= groups.keys(), 'unknown --input selector')
    check(not args.case or set(args.case) <= cases, 'unknown --case selector')
    selected = {case for names in groups.values() for plan in names.values()
                if (not args.input or plan['input'] in args.input) and (not args.case or plan['case'] in args.case)
                for case in (plan['case'],)}
    tasks = [(input_id, plans, selected, out) for input_id, plans in groups.items()
             if any(r['case'] in selected for r in plans.values())]
    check(tasks, 'no selected cases')
    summaries, proofs, errors = [], [], []
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for results, problems in pool.map(process_group, tasks):
            errors.extend(problems)
            for summary, proof in results:
                summaries.append(summary)
                proofs.append(proof)
    legacy.dump(out, 'summary.csv', development.union_columns(summaries))
    legacy.dump(out, 'raw_receipts.csv', development.union_columns(proofs))
    legacy.dump(out, 'errors.csv', errors)
    legacy.dump(out, 'status.csv', [dict(mode='holdout', requested=len(selected), audited=len(summaries),
                                       windows=400 * len(summaries), errors=len(errors))])
    check(not errors and len(summaries) == len(selected), 'independent holdout audit unsuccessful', out)
