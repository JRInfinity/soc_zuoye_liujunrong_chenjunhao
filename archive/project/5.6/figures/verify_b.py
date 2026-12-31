#!/usr/bin/env python3
"""Read-only B subset audit, including four historical U and four P40."""
import argparse
import sys
from collections import defaultdict, Counter
from pathlib import Path
from portable_verify import AuditError,read_csv,index_rows,field,integer,fail,check_masks_and_totals,check_control

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--compare',required=True);ap.add_argument('--timeline',required=True);ap.add_argument('--regions')
    args=ap.parse_args(); records=index_rows(Path(args.compare),12);cases=defaultdict(dict)
    counts=Counter(r['role'] for r in records.values())
    if counts!=Counter({'P40':4,'shift100':4,'shift198':4}):fail('b_compare.csv',f'角色数不符 {dict(counts)}')
    refs={r['input']:r for r in records.values() if r['role']=='P40'}
    if len(refs)!=4:fail('b_compare.csv','P40 输入不唯一')
    if args.regions:
        hot=defaultdict(lambda:Counter())
        for line,r in read_csv(Path(args.regions)):
            if r['area']=='all' and r['state'] in ('H0','H1'):
                for k in ('low','n'):hot[r['case']][k]+=integer(r,k,f'regions:{line}')
        for c,r in records.items():
            for a,b in (('hot_low','low'),('hot_n','n')):
                if integer(r,a,c)!=hot[c][b]:fail(c,f'{a} 与 regions 汇总不符')
    for line,r in read_csv(Path(args.timeline),args.timeline.endswith('.gz')):
        c=field(r,'case',f'timeline:{line}');j=integer(r,'slice',f'timeline:{line}')
        if j not in range(1,401) or j in cases[c]:fail(f'timeline:{line}',f'段号非法或重复 {c}/{j}')
        cases[c][j]=r
    old_u={r['base_case'] for r in refs.values()}
    if len(old_u)!=4 or set(cases)!=set(records)|old_u:fail('timeline',f'case 不符 expected={len(set(records)|old_u)} actual={len(cases)}')
    for c,slices in cases.items():
        if set(slices)!=set(range(1,401)):fail(c,'窗口不是完整 1–400')
        rows=[slices[j] for j in range(1,401)];s=records.get(c);role=s['role'] if s else 'U'
        check_masks_and_totals(c,rows,s);check_control(c,role,rows)
        base=s['base_case'] if s else c
        if base not in cases:fail(c,f'缺 U {base}')
        for j,r in enumerate(rows,1):
            for cpu in range(4):
                for k in ('inst','cycles'):
                    if integer(r,f'base_cpu{cpu}_{k}',c)!=integer(cases[base][j],f'cpu{cpu}_{k}',base):
                        fail(f'{c} slice={j}',f'CPU{cpu} {k} 分母不一致')
    for inp,r in refs.items():
        original=[integer(cases[r['case']][j],'gate',r['case']) for j in range(1,401)]
        for off in (100,198):
            c=inp+f'-shift{off}'
            if c not in cases:fail(inp,f'缺 {c}')
            expected=original[:5]+original[400-off:]+original[5:400-off]
            actual=[integer(cases[c][j],'gate',c) for j in range(1,401)]
            if expected!=actual:
                j=next(i+1 for i,(a,b) in enumerate(zip(expected,actual)) if a!=b)
                fail(c,f'位图错时不符 窗={j}')
    print('PASS B 12 对照 + 4 U、6400 窗；整数低段、摘要、配对 U、P40 控制及 8 条移位位图'+('、集中段汇总' if args.regions else ''))
    print('LIMIT 不重建原始 P/S 信号，不核验视频到期、请求响应或最长停顿；不代替全包审核')

if __name__=='__main__':
    try:main()
    except (AuditError,ValueError,OSError) as e:print(f'FAIL {e}',file=sys.stderr);sys.exit(1)
