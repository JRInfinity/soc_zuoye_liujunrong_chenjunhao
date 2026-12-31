#!/usr/bin/env python3
'''Cross-check the two 5.7C analyses over the same original four-core evidence.'''

from argparse import ArgumentParser
from collections import Counter
import csv
from fractions import Fraction
import gzip
from itertools import groupby
from pathlib import Path

import audit57 as legacy
from audit57c import output_path
from holdout import DYNAMIC, ROOT, plan_groups
from merge_audit import compare_summary, index
from raw_counters import CPU, NPU_NATIVE, STREAM_NATIVE, check, hash_file


NPU_MODELS = ('npu0', 'npu1')
MEDIA_MODELS = ('stream0', 'stream1')
TRANSPORT = ('new','accept','response','rejected','retry','inflight_delta','retained_delta')
NATIVE_DEVICES = tuple(f'{m}.{n}' for models, keys in ((NPU_MODELS, NPU_NATIVE), (MEDIA_MODELS, STREAM_NATIVE))
                       for m in models for n in keys.values())
DIRECT_WINDOWS = (
    'case', 'slice', 'begin_tick', 'end_tick', 'P', 'S', 'gate', 'width',
    'slots', 'grants', 'gate_idle', 'natural_idle', 'blocked0', 'blocked1', 'isp_loss', 'display_loss',
    *(f'bank{i}' for i in range(6)), *(f'past5_{i}' for i in range(6)),
    *(f'{signal}{i}' for signal in ('M','S') for i in range(4)),
    *(f'R{i}{j}' for i in range(4) for j in range(2)), *NATIVE_DEVICES,
    *(f'cpu{i}_{k}' for i in range(4) for k in CPU),
    *(f'device{i}_{k}' for i in range(4) for k in TRANSPORT),
    'cpu1_state', 'cpu3_state',
)
ALIAS_WINDOWS = {
    'p_mask':'p_valid', 's_mask':'s_valid', 'dma_budget.slots':'slots', 'dma_budget.grants':'grants',
    'npu0':'grant0', 'npu1':'grant1', 'isp':'grant_isp', 'display':'grant_display',
    'tiles0':'npu0_tiles', 'tiles1':'npu1_tiles', 'blocked':'gate_idle',
    **{f'reads{i}':f'cpu{i}_reads' for i in range(4)}, **{f'targets{i}':f'cpu{i}_targets' for i in range(4)},
    **{f'base_cpu{i}_{k}':f'u_cpu{i}_{k}' for i in range(4) for k in ('inst','cycles')},
}
for cpu, name in ((0, 'work_'), (2, 'work_cpu2_')):
    for src, dest in (('MemRead','read'), ('loads','read'), ('MemWrite','write'), ('stores','write'),
                      ('IntAlu','alu'), ('IntMult','mul'), ('total','total')):
        ALIAS_WINDOWS[name+src] = f'cpu{cpu}_commit_{dest}'


def compressed(path):
    with gzip.open(path, 'rt', encoding='utf-8', newline='') as source:
        yield from csv.DictReader(source)


def approved_waves(names):
    review = ROOT / 'reviewC'
    if names:
        check(all(Path(x).name == x and x not in ('.','..') for x in names), 'wave names must be reviewC children')
        candidates = (review / path for path in names)
    else:
        candidates = sorted(review.glob('wave-*'))
    result = {}
    for wave in candidates:
        state = wave / 'status.csv'
        if not state.is_file() and not names:
            continue
        status = legacy.csvrows(state)
        check(len(status) == 1 and status[0]['mode'] == 'holdout', wave, 'not an independent holdout audit')
        if status[0]['errors'] != '0' and not names:
            continue
        summary, receipts = (index(wave / name) for name in ('summary.csv','raw_receipts.csv'))
        check(status[0]['errors'] == '0' and len(summary) == int(status[0]['audited'])
              and len(summary) == int(status[0]['requested']) and summary.keys() == receipts.keys(),
              wave, 'independent wave receipt invalid')
        for case, proof in receipts.items():
            row = summary[case]
            key = wave / row['input'] / row['role']
            if case in result:
                _, earlier, original = result[case]
                check(earlier == row and proof == original, case, 'conflicting successful audit waves')
                continue
            result[case] = key, row, proof
    return result


def view_window(row, decision, plan):
    exported = {k: row[k] for k in DIRECT_WINDOWS}
    exported.update({k: row[v] for k,v in ALIAS_WINDOWS.items()})
    exported.update(program=plan['program'], role=plan['role'], layout=plan['bank'],
                    base_case=plan['base_case'], cpu0_state=row['cpu0_phase'] if plan['program'] in DYNAMIC else 'steady',
                    mask=format(int(row['mask']), 'x'), first_block_tick=row['first_block_tick'],
                    first_block_npu=row['first_block_npu'])
    for key in ('s_cpu','p_cpu','p_npu'):
        exported[key] = 'NA' if int(row[key]) < 0 else row[key]
    for key in ('matched','quiet','dense'):
        exported[key] = decision[key] if decision else '0'
    return exported


def compare_values(case, row, expected, differ, totals, section):
    for field, want in expected.items():
        totals[section] += 1
        want = str(want)
        observed = row.get(field)
        if observed != want:
            differ.append(dict(case=case, section=section, slice=row['slice'], field=field,
                               main=observed if observed is not None else '<missing>', independent=want))


def compare_case(case, main_rows, audit_root, plan, receipt):
    check(len(main_rows) == 400, case, 'main window count')
    independent = list(compressed(audit_root / 'windows.csv.gz'))
    decisions = legacy.csvrows(audit_root / 'audited_decisions.csv')
    chosen = {int(r['slice']): r for r in decisions}
    check(len(independent) == 400 and set(chosen) == set(range(5,400)) and len(chosen) == len(decisions),
          case, 'independent decision and window coverage')
    execution = legacy.csvrows(ROOT / 'analysis' / case / receipt['attempt'] / 'execution.csv')
    check(len(execution) == 400, case, 'main independent execution summary count')
    paired = legacy.csvrows(ROOT / 'analysis' / case / receipt['attempt'] / 'paired_100us.csv')
    check(len(paired) == 400, case, 'main paired summary count')
    totals, differences = Counter(), []
    for i, (primary, other, executed, pair) in enumerate(zip(main_rows, independent, execution, paired, strict=True), 1):
        check(all(row['case'] == case and int(row['slice']) == i for row in (primary, other, executed, pair)),
              case, i, 'case identity and window order')
        action = chosen.get(i-1)
        expected = view_window(other, action, plan)
        compare_values(case, primary, expected, differences, totals, 'windows')
        gate_fields = ('gate', 'width', 'matched', 'quiet', 'dense', 'first_block_tick', 'first_block_npu',
                       'slots', 'grants', 'blocked', 'npu0','npu1','isp','display')
        expected_exec = {k:expected[k] for k in gate_fields}
        expected_exec.update(
            decision_tick=other['begin_tick'], period=24 if plan['role']=='U' else 40,
            pulse=0, reason='disabled' if action else 'warm',
            changed=int(i>1 and independent[i-2]['gate'] != other['gate']),
            width_change=int(i>1 and independent[i-2]['width'] != other['width']),
        )
        if action:
            previous = independent[i-2]
            expected_exec.update(
                P='' if previous['P']=='NA' else previous['P'], S='' if previous['S']=='NA' else previous['S'],
                p_valid=previous['p_valid'], s_valid=previous['s_valid'], leader=previous['s_cpu'],
                high=int(previous['S']!='NA' and Fraction(previous['S']) > Fraction(28, 25)),
                bank_counts='|'.join(previous[f'past5_{s}'] for s in range(6)),
                targets='|'.join(previous[f'cpu{cpu}_targets'] for cpu in range(4)),
                waits='|'.join(previous[f'cpu{cpu}_target_ticks'] for cpu in range(4)),
            )
            for field in ('S0','S1','S2','S3','R00','R01','R10','R11','R20','R21','R30','R31'):
                expected_exec[field] = '' if previous[field] == 'NA' else previous[field]
            check(str(action['next_width']) == other['width'] and action['width'] == previous['width'],
                  case, i, 'independent applied width must follow previous decision')
        compare_values(case, executed, expected_exec, differences, totals, 'execution')
        expected_pair = {
            'begin_us': (i-1)*100, 'end_us':i*100, 'mask':expected['mask'],
            'low':int(int(other['mask'])!=0), 'slots':other['slots'], 'grants':other['grants'],
            'blocked':other['gate_idle'], 'isp_loss':other['isp_loss'], 'display_loss':other['display_loss'],
            'npu0':other['npu0_tiles'], 'npu1':other['npu1_tiles'],
        }
        compare_values(case, pair, expected_pair, differences, totals, 'paired')
        for cpu in range(4):
            key = f'cpu{cpu}_ratio'
            totals['paired'] += 1
            if abs(Fraction(pair[key])-Fraction(other[key])) > Fraction(1, 10**12):
                differences.append(dict(case=case, section='paired', slice=i, field=key,
                                        main=pair[key], independent=other[key]))
    return totals, differences


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--partial', type=Path, metavar='MAIN_WINDOWS')
    p.add_argument('--main', type=Path, default=ROOT / 'tables' / 'windows.csv.gz')
    p.add_argument('--summary', type=Path)
    p.add_argument('--wave', action='append', help='select one or more successful poller wave directories')
    p.add_argument('--output', default='crosscheck')
    args = p.parse_args()
    out = output_path(args.output)
    windows = args.partial or args.main
    summary_path = args.summary or windows.with_name('summary.csv')
    input_digests = {path: hash_file(path) for path in (windows, summary_path)}
    primary_summary = index(summary_path)
    plan = {r['case']: r for rows in plan_groups().values() for r in rows.values()}
    sources = approved_waves(args.wave)
    progress, all_differences = [], []
    seen = set()
    compared = set()
    for case, rows in groupby(compressed(windows), key=lambda r:r['case']):
        check(case in plan and case not in seen, case, 'main windows outside frozen plan or noncontiguous')
        seen.add(case)
        if case not in sources:
            continue
        folder, summary, proof = sources[case]
        values, differences = compare_case(case, list(rows), folder, plan[case], proof)
        n, diff = compare_summary(case, summary, primary_summary[case])
        differences.extend(dict(case=case, section='summary', slice='', field=d['column'],
                                main=d['main_summary'], independent=d['independently_checked']) for d in diff)
        progress.append(dict(case=case, windows=400, decision_points=395,
                             fields_windows=values['windows'], fields_execution=values['execution'],
                             fields_paired=values['paired'], fields_summary=n, mismatches=len(differences)))
        compared.add(case)
        all_differences.extend(differences)
        print(case, 'windows', 400, 'mismatches', len(differences), flush=True)
    stable = all(digest == hash_file(path) for path, digest in input_digests.items())
    legacy.dump(out, 'checks.csv', progress)
    legacy.dump(out, 'differences.csv', all_differences)
    legacy.dump(out, 'status.csv', [dict(cases_expected=len(plan), cases_main=len(seen), cases_audited=len(sources),
                                       cases_compared=len(compared), windows_compared=400*len(compared),
                                       action_points_compared=395*len(compared), mismatches=len(all_differences),
                                       input_windows_sha256=input_digests[windows][1],
                                       input_summary_sha256=input_digests[summary_path][1], input_stable=int(stable))])
    check(stable and bool(compared) and not all_differences and
          (args.partial or set(plan) == seen == compared == set(sources)),
          'crosscheck incomplete or differences detected', out)


if __name__ == '__main__':
    main()
