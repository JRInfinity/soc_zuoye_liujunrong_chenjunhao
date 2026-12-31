#!/usr/bin/env python3
'''Join independently reviewed waves and verify selected shared main-summary quantities.'''

from argparse import ArgumentParser
from collections import Counter
from fractions import Fraction
from pathlib import Path

import audit57 as legacy
import audit57b as development
from audit57c import output_path
from holdout import plan_groups, ROOT
from raw_counters import check


def index(path):
    rows = legacy.csvrows(path)
    result = {row['case']: row for row in rows}
    check(len(rows) == len(result), path, 'case rows are not unique')
    return result


def compare_summary(case, independent, main):
    exact = ('base_case','low_slices','low_core_slices','tiles','npu0_tiles','npu1_tiles',
             'slots','grants','natural_idle','gate_idle','isp_loss','display_loss','isp_due','display_due',
             'isp_delivered','display_delivered','gate_windows','width_changes','gate_changes',
             *(f'cpu{i}_{key}' for i in range(4) for key in ('inst', 'cycles')))
    pairs = [(name, name, False) for name in exact] + [
        ('longest_low','longest_low_slices', False), ('low_mask','low_mask', False),
        *((f'width{w}_windows', f'width{w}', False) for w in (0,4,8,12)),
        *((f'cpu{i}_ratio', f'cpu{i}_ratio', True) for i in range(4)),
        *((f'u_cpu{i}_{key}', f'base_cpu{i}_{key}', False) for i in range(4) for key in ('inst', 'cycles')),
        ('pass20','pass20',False), ('pass40','pass40',False), ('pass80','pass80',False),
        ('pass_unlimited','pass_unlimited',False),
    ]
    errors = []
    checked = 0
    for origin, dest, approximate in pairs:
        if not (origin in independent and dest in main and main[dest] != ''):
            continue
        checked += 1
        expected, actual = independent[origin], main[dest]
        same = abs(Fraction(expected) - Fraction(actual)) <= Fraction(1, 10**12) if approximate else expected == actual
        if not same:
            errors.append(dict(case=case, column=dest, independently_checked=expected, main_summary=actual))
    check(checked >= 17, case, 'not enough shared original summary fields for comparison', checked)
    return checked, errors


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('waves', nargs='+', help='names of the direct reviewC directories')
    p.add_argument('--output', default='combined')
    p.add_argument('--partial', action='store_true')
    p.add_argument('--main-summary', type=Path)
    args = p.parse_args()
    out = output_path(args.output)
    plan = {v['case']: v for group in plan_groups().values() for v in group.values()}
    summary, receipts, sources = {}, {}, {}
    for name in args.waves:
        check(Path(name).name == name and name not in ('.','..'), 'direct review directory expected', name)
        wave = ROOT / 'reviewC' / name
        status = legacy.csvrows(wave / 'status.csv')
        rows = index(wave / 'summary.csv')
        raw = index(wave / 'raw_receipts.csv')
        check(len(status) == 1 and status[0]['mode'] == 'holdout' and status[0]['errors'] == '0'
              and int(status[0]['audited']) == len(rows) == int(status[0]['requested'])
              and int(status[0]['windows']) == 400 * len(rows) and raw.keys() == rows.keys(),
              name, 'wave must have succeeded before merge')
        for case, row in rows.items():
            if case in summary:
                check(summary[case] == row and receipts[case] == raw[case], case, 'conflicting duplicate audit waves')
            else:
                summary[case], receipts[case], sources[case] = row, raw[case], name
    check(summary and summary.keys() <= plan.keys(), 'audits outside frozen plan')
    if not args.partial:
        check(summary.keys() == plan.keys(), 'incomplete independent holdout audit', sorted(plan.keys()-summary.keys()))
    comparisons, errors = [], []
    if args.main_summary:
        expected = index(args.main_summary)
        check(summary.keys() <= expected.keys(), 'missing main results')
        for case in plan:
            if case not in summary:
                continue
            count, differing = compare_summary(case, summary[case], expected[case])
            comparisons.append(dict(case=case, fields=count, mismatches=len(differing)))
            errors.extend(differing)
    legacy.dump(out, 'summary.csv', development.union_columns([summary[c] for c in plan if c in summary]))
    legacy.dump(out, 'raw_receipts.csv', development.union_columns([receipts[c] for c in plan if c in receipts]))
    legacy.dump(out, 'wave_index.csv', [dict(case=c,wave=sources[c]) for c in plan if c in sources])
    legacy.dump(out, 'matches.csv', comparisons)
    legacy.dump(out, 'differences.csv', errors)
    roles = Counter(v['role'] for v in summary.values())
    legacy.dump(out, 'status.csv', [dict(expected=len(plan), audited=len(summary), windows=400 * len(summary),
                                       score_fields=sum(r['fields'] for r in comparisons), score_mismatches=len(errors),
                                       **{f'role_{key}': val for key, val in sorted(roles.items())})])
    check(not errors, 'differences between independently verified and main output results', out)


if __name__ == '__main__':
    main()
