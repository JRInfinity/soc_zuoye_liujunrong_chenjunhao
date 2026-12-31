#!/usr/bin/env python3
'''Independently audit 5.7C attempts directly from gem5 evidence.'''

import argparse
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import traceback

import audit57 as legacy
import audit57b as development
from raw_counters import check, load


HERE = Path(__file__).absolute().parent
ROOT = HERE.parent
OLD = ROOT.parent / '5.7B'
ROLES = ('U', 'F40', 'P40', 'P12', 'Boost', 'Joint')
REGRESSION = (
    'PHASE-H0-U', 'PHASE-H0-F40', 'PHASE-H0-Joint',
    'STREAM-H1-U', 'STREAM-H1-F40', 'STREAM-H1-Joint', 'STREAM-H1-P12',
)
REGRESSION_FILES = (
    'activity_edges.jsonl', 'bank_decisions.jsonl', 'chain.tsv', 'cpu0_phase.tsv',
    'cpu0_service.bin', 'edges.jsonl', 'first_block.jsonl', 'first_release.jsonl',
    'mapping.json', 'openings.jsonl', 'probe.jsonl', 'probe_schema.json',
    'release_witness.jsonl', 'switch_control.jsonl', 'switches.tsv',
)


def read_development(directory, program, bank, role):
    if role in development.NEW_MODES:
        return development.read_activity(directory, program, bank, role)
    development.normalized_command(directory)
    check(legacy.sha(directory / 'system_used.py') == legacy.sha(OLD / 'system_direction.py'),
          directory, 'invoked baseline configuration differs from 5.7B')
    return legacy.inspect(directory, program, bank, role, historic=True)


def compare_regression(case):
    program, bank, role = case.split('-')
    old, new = (legacy.findrun(root, case) for root in (OLD, ROOT))
    check(old and new, case, 'missing successful archived attempt', old, new)
    original = read_development(old, program, bank, role)
    reproduced = read_development(new, program, bank, role)
    comparison, differences = development.compare_baseline(old, new, original, reproduced)
    comparison['fields_checked'] += development.compare(
        case, 'deterministic_streams',
        {k: original['proof'].get(k) for k in REGRESSION_FILES},
        {k: reproduced['proof'].get(k) for k in REGRESSION_FILES}, differences,
    )
    comparison['mismatches'] = len(differences)
    comparison['reference_run'] = old.relative_to(OLD).as_posix()
    comparison['run'] = new.relative_to(ROOT).as_posix()
    return comparison, differences


def safely(task):
    fn, name = task
    try:
        value = fn(name)
    except Exception:
        return None, {'selection': name, 'error': traceback.format_exc()}
    return value, None


def output_path(name):
    check(name and name not in ('.', '..') and Path(name).name == name,
          'output must name a fresh direct child of reviewC')
    out = HERE / name
    out.mkdir(exist_ok=False)
    return out


def run_regression(args, out):
    selected = list(dict.fromkeys(args.case or REGRESSION))
    check(set(selected) <= set(REGRESSION), 'unknown regression cases', selected)
    receipts, differences, errors = [], [], []
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for value, error in pool.map(safely, [(compare_regression, name) for name in selected]):
            if error:
                errors.append(error)
                print(error['selection'], 'ERROR', error['error'], flush=True)
                continue
            receipt, disagree = value
            receipts.append(receipt)
            differences.extend(disagree)
            print(receipt['case'], 'windows', receipt['windows'], 'differences', len(disagree), flush=True)
    legacy.dump(out, 'regression.csv', receipts)
    legacy.dump(out, 'differences.csv', differences)
    legacy.dump(out, 'errors.csv', errors)
    legacy.dump(out, 'status.csv', [dict(mode='regression', requested=len(selected),
                                       audited=len(receipts), fields=sum(r['fields_checked'] for r in receipts),
                                       errors=len(errors), mismatches=len(differences))])
    check(not errors and not differences and len(receipts) == len(selected), 'review failed', out)


def init():
    # The preserved intake checks verify firmware and calibrations from their frozen originals.
    # All regression candidates still use the new root for attempt discovery and receipt comparison.
    legacy.ROOT = development.ROOT = OLD


init()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=('regression', 'holdout'))
    p.add_argument('--case', action='append')
    p.add_argument('--input', action='append')
    p.add_argument('--jobs', type=int, default=2)
    p.add_argument('--output', default=datetime.now(timezone.utc).strftime('run-%Y%m%dT%H%M%S.%fZ'))
    args = p.parse_args()
    check(1 <= args.jobs <= 4, 'independent read worker count 1-4')
    out = output_path(args.output)
    if args.mode == 'regression':
        check(not args.input, 'regression expects --case')
        run_regression(args, out)
    else:
        from holdout import run_holdout
        run_holdout(args, out)


if __name__ == '__main__':
    main()
