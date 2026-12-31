#!/usr/bin/env python3
"""Read-only case/window audit for a completed stage, not a whole-package audit."""
import argparse
import sys
from collections import defaultdict
from pathlib import Path
from portable_verify import AuditError,read_csv,index_rows,field,integer,fail,check_masks_and_totals,check_control

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--summary',required=True)
    ap.add_argument('--timeline',required=True)
    args=ap.parse_args()
    summaries=index_rows(Path(args.summary)); cases=defaultdict(dict)
    for line,r in read_csv(Path(args.timeline),args.timeline.endswith('.gz')):
        c=field(r,'case',f'timeline:{line}');j=integer(r,'slice',f'timeline:{line}')
        if j not in range(1,401) or j in cases[c]:fail(f'timeline:{line}',f'{c} 段号非法或重复: {j}')
        cases[c][j]=r
    if set(summaries)!=set(cases):fail('case',f'摘要与时间线不一致: missing={sorted(set(summaries)-set(cases))[:4]} extra={sorted(set(cases)-set(summaries))[:4]}')
    for c,s in summaries.items():
        if set(cases[c])!=set(range(1,401)):fail(c,'窗口不是完整 1–400')
        rows=[cases[c][j] for j in range(1,401)]
        check_masks_and_totals(c,rows,s);check_control(c,s['role'],rows)
        base=field(s,'base_case',c)
        if base not in cases:fail(c,f'阶段文件缺配对 U {base}')
        for j,r in enumerate(rows,1):
            for cpu in range(4):
                for k in ('inst','cycles'):
                    if integer(r,f'base_cpu{cpu}_{k}',c)!=integer(cases[base][j],f'cpu{cpu}_{k}',base):
                        fail(f'{c} 窗 {j}',f'CPU{cpu} {k} 配对不一致')
    print(f'PASS 子集 cases={len(cases)} windows={len(cases)*400}; 此结果不是全包验收')
    print('LIMIT 表中 P/S 作为输入：不能由此独立重建原始信号或核验响应及最长停顿')

if __name__=='__main__':
    try:main()
    except (AuditError,ValueError,OSError) as e:
        print(f'FAIL {e}',file=sys.stderr);sys.exit(1)
