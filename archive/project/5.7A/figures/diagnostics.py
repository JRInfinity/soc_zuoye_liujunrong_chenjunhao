#!/usr/bin/env python3
"""SOC57A. Descriptive next-window diagnostics, read-only with respect to source data."""
import argparse
from collections import defaultdict, Counter
import csv
from fractions import Fraction as Q
from hashlib import sha256
import gzip
import io
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
PROGRAMS = ('CHASE', 'LIGHT', 'HEAVY', 'STREAM', 'PHASE')
LAYOUTS = ('H0', 'H1')
ROLES = ('U', 'F40', 'P40')
SIGNALS = ('M0', 'Mmax', 'S0', 'S')
TASKS = ('any', 'new', 'cpu0', 'new0')
NA = 'NA'


def check(cond, msg):
    if not cond:
        raise ValueError(msg)


def number(s):
    if s.strip().upper() in ('NA', 'N/A', '', 'NONE', 'NAN', '-'):
        return None
    return Q(s)


def mask(s):
    s = s.strip().lower()
    x = int(s, 16 if s.startswith('0x') or len(s) == 1 else 10)
    check(0 <= x < 16, ('mask', s))
    return x


def ratio(n, d):
    return n / d if d else NA


def quad(k):
    return k in ('cpu0', 'new0')


def in_scope(r, task):
    return not (task == 'new' and r['mask']) and not (task == 'new0' and r['mask'] & 1)


def positive(r, task):
    return int(bool(r['next_mask'] & (1 if quad(task) else 15)))


def classify(r, task, signal='S'):
    if not in_scope(r, task):
        return 'excluded'
    v = r[signal]
    if v is None:
        return 'missing_low' if positive(r, task) else 'missing_ok'
    if v > Q(28, 25):
        return 'TP' if positive(r, task) else 'FP'
    return 'FN' if positive(r, task) else 'TN'


def read_table(path):
    groups = defaultdict(dict)
    need = set(('case program layout role slice P S M0 S0 M1 S1 M2 S2 M3 S3 mask '
                'cpu0_state cpu1_state cpu3_state gate reads0 targets0 tiles0 tiles1').split())
    with (gzip.open if path.suffix == '.gz' else open)(path, 'rt', encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        check(reader.fieldnames is not None and need <= set(reader.fieldnames), ('header', need - set(reader.fieldnames or ())))
        for row in reader:
            canonical = {'B1024_000': 'H0', 'B000_1024': 'H1'}.get(row['layout'], row['layout'])
            key = row['program'], canonical, row['role']
            i = int(row['slice'])
            check(1 <= i <= 400 and i not in groups[key], ('slice', key, i))
            groups[key][i] = {c: row[c] for c in need}
    all_keys = [(p, l, m) for p in PROGRAMS for l in LAYOUTS for m in ROLES]
    check(set(groups) == set(all_keys), ('roles', set(groups) ^ set(all_keys)))
    names = set()
    for key in all_keys:
        ids = {r['case'] for r in groups[key].values()}
        check(len(groups[key]) == 400 and len(ids) == 1 and ids.isdisjoint(names), ('run', key, ids))
        names |= ids
    results = []
    for p, l, m in all_keys:
        if m != 'F40':
            continue
        rows = groups[p, l, m]
        for i in range(5, 400):
            r, after = rows[i], rows[i + 1]
            check(r['gate'].strip().lower() in ('0', '0.0', 'false', 'off'), ('F40 gate', r))
            ms = [number(r['M' + str(k)]) for k in range(4)]
            ss = [number(r['S' + str(k)]) for k in range(4)]
            s, v = number(r['S']), number(r['P'])
            check(v is None or 0 <= v <= 1, ('P', r))
            check(all(x is None or x >= 0 for x in ss + ms), ('negative signal', r))
            check(s == max((x for x in ss if x is not None), default=None), ('S maximum', r))
            check((int(r['targets0']) >= 32) == (ss[0] is not None), ('S0 eligibility', r))
            band = ('NA' if v is None else 'not_high' if v <= Q(17, 20) else
                    '85_90' if v <= Q(9, 10) else '90_95' if v <= Q(19, 20) else '95_100')
            results.append(dict(case=r['case'], program=p, layout=l, slice=i, next_slice=i+1, end_us=i*100,
                                cpu0_state=r['cpu0_state'], cpu1_state=r['cpu1_state'], cpu3_state=r['cpu3_state'],
                                mask=mask(r['mask']), next_mask=mask(after['mask']), P=v, band=band,
                                high_p=int(v is not None and v > Q(17, 20)),
                                M0=ms[0], Mmax=max((x for x in ms if x is not None), default=None), S0=ss[0], S=s,
                                reads0=int(r['reads0']), targets0=int(r['targets0']),
                                common=int(ms[0] is not None and ss[0] is not None),
                                p_raw=r['P'], m0_raw=r['M0'], s0_raw=r['S0'], s_raw=r['S']))
    check(len(results) == 3950, 'F40 pair count')
    for key in ('P', *SIGNALS):
        ranks = {x:i for i,x in enumerate(sorted({r[key] for r in results if r[key] is not None}))}
        for r in results:
            # Integer ranks preserve exact ties of the supplied decimal/fraction values.
            r['_'+key] = ranks.get(r[key])
    for r in results:
        r['_alerts'] = {k: int(r[k] > Q(28,25)) for k in ('S', 'S0') if r[k] is not None}
        r['_out'] = {t: positive(r,t) for t in TASKS}
    return results


def auc2(rows, task, signal):
    """Return twice the Mann-Whitney numerator and number of comparable pairs, by case and P band."""
    cases, bands = defaultdict(list), defaultdict(list)
    for r in rows:
        x = r['_'+signal], r['_out'][task]
        cases[r['case']].append(x)
        bands[r['case'], r['band']].append(x)

    def scores(parts):
        num = den = 0
        for jets in parts.values():
            neg = pos = 0
            previous = None
            for rank, event in sorted(jets):
                if rank != previous:
                    previous = rank
                    below = neg
                if event:
                    num += neg + below
                    pos += 1
                else:
                    neg += 1
            den += neg * pos
        return num, den

    return (*scores(cases), *scores(bands))


def groups_for(rows):
    for scope, key in (
        ('case', lambda r: (r['case'], 'all')),
        ('program', lambda r: (r['program'], 'all')),
        ('cpu0_phase', lambda r: (r['case'], r['cpu0_state'])),
        ('other_phase', lambda r: (r['case'], r['cpu1_state']+'|'+r['cpu3_state'])),
        ('joint_phase', lambda r: (r['case'], '|'.join(r['cpu'+c+'_state'] for c in ('0','1','3')))),
        ('half', lambda r: (r['case'], 'first' if r['slice'] <= 200 else 'last')),
        ('stride5', lambda r: (r['case'], str((r['slice']-5) % 5))),
        ('p_band', lambda r: (r['case'], r['band'] if r['high_p'] else 'skip')),
    ):
        grouped = defaultdict(list)
        for r in rows:
            grouped[key(r)].append(r)
        if scope == 'p_band':
            for name in dict.fromkeys(r['case'] for r in rows):
                for band in ('85_90', '90_95', '95_100'):
                    grouped.setdefault((name,band), [])
        for (key_name, phase), part in grouped.items():
            if phase != 'skip':
                yield scope, key_name, phase, part


def breakdown(rows):
    for scope, key, phase, group in groups_for(rows):
        high = [r for r in group if r['high_p']]
        for task in TASKS:
            total = [r for r in group if in_scope(r, task)]
            pool = [r for r in high if in_scope(r, task)]
            n = len(pool)
            base_events = sum(r['_out'][task] for r in pool)
            missing_p = sum(r['P'] is None for r in total)
            low_p = len(total) - n - missing_p
            events = sum(r['_out'][task] for r in total)
            const = dict(scope=scope, group=key, stratum=phase, target=task, all_n=len(total), all_events=events,
                         p_missing=missing_p, p_not_high=low_p, high_n=n, high_events=base_events,
                         high_risk=ratio(base_events,n))
            for support in ('own', 'common'):
                for signal in SIGNALS:
                    xs = [r for r in pool if r['common'] or (support == 'own' and r[signal] is not None)]
                    good_n = len(xs)
                    good_events = sum(r['_out'][task] for r in xs)
                    n1, d1, n2, d2 = auc2(xs, task, signal)
                    p1, a, p2, b = auc2(xs, task, 'P')
                    check((a,b) == (d1,d2), 'support mismatch')
                    bins = alert_n = hit = fp = miss = tn = NA
                    if signal.startswith('S'):
                        bins = Counter((r['_alerts'][signal], r['_out'][task]) for r in xs)
                        hit, fp, miss, tn = [bins[q] for q in ((1,1), (1,0), (0,1), (0,0))]
                        alert_n = hit + fp
                        check(hit+miss == good_events and hit+fp+miss+tn == good_n, 'confusion')
                    yield dict(**const, support=support, signal=signal, valid=good_n, coverage=ratio(good_n,n),
                               valid_events=good_events, valid_risk=ratio(good_events,good_n),
                               missing=n-good_n, missing_events=base_events-good_events,
                               pos_neg_pairs=d1, rank_score_x2=n1, p_rank_score_x2=p1,
                               auc=ratio(n1,2*d1), auc_p=ratio(p1,2*d1),
                               band_pairs=d2, band_rank_score_x2=n2, band_p_score_x2=p2,
                               band_auc=ratio(n2,2*d2), band_auc_p=ratio(p2,2*d2),
                               alerts=alert_n, tp=hit, fp=fp, fn=miss, tn=tn,
                               alert_risk=ratio(hit,alert_n) if bins != NA else NA,
                               recall=ratio(hit,good_events) if bins != NA else NA,
                               fpr=ratio(fp,good_n-good_events) if bins != NA else NA)


def case_risks(stats):
    board = {}
    for r in stats:
        if r['scope'] != 'case' or r['support'] != 'own':
            continue
        name, task, signal = r['group'], r['target'], r['signal']
        row = board.setdefault(name, dict(case=name, pairs=r['all_n'], p_missing=r['p_missing'],
                                          p_not_high=r['p_not_high'], high_p=r['high_n']))
        if signal == 'M0':
            row['n_'+task] = r['high_n']
            row['events_'+task] = r['high_events']
        row['auc_'+signal+'_'+task] = r['auc']
        row['auc_P_for_'+signal+'_'+task] = r['auc_p']
        if signal == 'S':
            for c in ('valid', 'alerts', 'tp', 'fp', 'fn', 'tn'):
                row['S_'+c+'_'+task] = r[c]
        if signal != 'S':
            row[signal+'_valid_'+task] = r['valid']
    return list(board.values())


def exported(r):
    return {k: (NA if v is None else str(v) if isinstance(v,Q) else v)
            for k,v in r.items() if not k.startswith('_')}


def examples(rows):
    seen = set()
    for r in rows:
        if not r['high_p']:
            continue
        for t in TASKS:
            cls = classify(r,t)
            key = r['case'], t, cls
            if cls != 'excluded' and key not in seen:
                seen.add(key)
                yield dict(**exported(r), target=t, alert_class=cls)


def csvdata(rows, default=None):
    stream = io.StringIO(newline='')
    names = list(rows[0]) if rows else default
    check(names, 'empty CSV schema')
    w = csv.DictWriter(stream, fieldnames=names, lineterminator='\n')
    w.writeheader()
    w.writerows(rows)
    return stream.getvalue().encode('utf-8'), len(rows), len(names)


def small_test():
    rows = []
    for case, a, b in [('x', [1,2,3,3], [1,1,0,1]), ('y', [2,3], [0,1])]:
        for score, y in zip(a,b):
            rows.append(dict(case=case, band='b' if score == 3 else 'a', _M0=score, _out={'any':y}))
    check(auc2(rows, 'any', 'M0') == (3,4,1,1), 'ties, within-case, band support')
    check(auc2([], 'any', 'M0') == (0,0,0,0), 'empty stratum')
    check(mask('a') == mask('0xa') == mask('10') == 10, 'mask syntax')
    x = dict(mask=2, next_mask=1, S=Q('1.12'))
    check(classify(x,'new0') == 'FN' and classify(x,'new') == 'excluded', 'signal boundary')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=HERE.parent/'windows.csv.gz')
    parser.add_argument('--out', type=Path, default=HERE/'out')
    parser.add_argument('--selftest', action='store_true')
    args = parser.parse_args()
    small_test()
    if args.selftest:
        print('Synthetic unit checks passed (not scientific results).')
        return
    sys.dont_write_bytecode = True
    from panel import risk_svg, signals_svg
    import xml.etree.ElementTree as ET
    rows = read_table(args.input)
    summaries = list(breakdown(rows))
    briefs = case_risks(summaries)
    check(len(briefs) == 10 and all(b['pairs'] == 395 for b in briefs), 'case coverage')
    info = []
    for i, path in enumerate((args.input, Path(__file__), HERE/'panel.py', HERE/'README.md', HERE/'test_synthetic.py')):
        data = path.read_bytes()
        info.append(dict(kind='input' if not i else 'source', file=path.name, rows=12000 if not i else NA,
                         cols=NA, bytes=len(data), sha256=sha256(data).hexdigest(), content_sha256=NA))
    items = {}
    for name, values, default in [
        ('case_risk.csv', briefs, None),
        ('risk_strata.csv', summaries, None),
        ('pairs.csv.gz', [exported(r) for r in rows], None),
        ('examples.csv', list(examples(rows)), [*exported(rows[0]), 'target', 'alert_class']),
    ]:
        data, n, cols = csvdata(values,default)
        payload = gzip.compress(data, compresslevel=6, mtime=0) if name.endswith('.gz') else data
        if name.endswith('.gz'):
            check(gzip.decompress(payload) == data, 'gzip')
        items[name] = payload
        info.append(dict(kind='table', file=name, rows=n, cols=cols, bytes=len(payload),
                         sha256=sha256(payload).hexdigest(), content_sha256=sha256(data).hexdigest()))
    for name, svg in [('risk.svg',risk_svg(briefs)), ('signals.svg',signals_svg(rows))]:
        data = svg.encode('utf-8')
        ET.fromstring(data)
        items[name] = data
        info.append(dict(kind='chart', file=name, rows=NA, cols=NA, bytes=len(data),
                         sha256=sha256(data).hexdigest(), content_sha256=NA))
    args.out.mkdir(parents=True, exist_ok=True)
    check(not any(args.out.iterdir()), f'Refusing to overwrite {args.out}')
    items['receipt.csv'] = csvdata(info)[0]
    for name, data in items.items():
        with (args.out/name).open('xb') as dst:
            dst.write(data)
        check((args.out/name).read_bytes() == data, ('write', name))
    print(f'F40 cases={len(briefs)}, candidate pairs={len(rows)}, high P={sum(r["high_p"] for r in rows)}, outputs={args.out}')


if __name__ == '__main__':
    main()
