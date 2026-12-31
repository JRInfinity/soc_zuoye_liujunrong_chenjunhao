#!/usr/bin/env python3
"""Read-only verification of the portable 5.6 tables (Python >= 3.10)."""
import argparse
import csv
import gzip
import math
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

class AuditError(Exception):
    pass

def fail(where, message):
    raise AuditError(f'{where}: {message}')

def read_csv(path, compressed=False):
    op = gzip.open if compressed else open
    with op(path, 'rt', encoding='utf-8-sig', newline='') as f:
        reader=csv.DictReader(f)
        if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames):
            fail(path.name,'缺失或重复表头')
        for line,row in enumerate(reader,2):
            if None in row: fail(f'{path.name}:{line}','列数超过表头')
            if any(v is None for v in row.values()): fail(f'{path.name}:{line}','列数少于表头')
            yield line,row

def field(row,key,where):
    val=row.get(key)
    if val is None or val=='': fail(where,f'缺少字段或值 {key}')
    return val

def integer(row,key,where):
    val=field(row,key,where)
    try: return int(val)
    except ValueError: fail(where,f'{key} 不是整数: {val!r}')

def fraction(row,key,where):
    x=row.get(key,'')
    if x in ('','NA','None','nan','NaN'): return None
    try: return Fraction(x)
    except (ValueError,ZeroDivisionError): fail(where,f'{key} 不是有效数值: {x!r}')

def check_int(row,key,value,where):
    if integer(row,key,where)!=value:
        fail(where,f'{key} 原表={row[key]} 重算={value}')

def check_float(row,key,value,where):
    actual=fraction(row,key,where)
    if actual is None: fail(where,f'{key} 缺失')
    if not math.isclose(float(actual),float(value),rel_tol=1e-10,abs_tol=1e-12):
        fail(where,f'{key} 原表={row[key]} 重算={float(value):.17g}')

def index_rows(path, expected=None):
    out={}
    for line,r in read_csv(path):
        c=field(r,'case',f'{path.name}:{line}')
        if c in out: fail(f'{path.name}:{line}',f'case 重复 {c}')
        out[c]=r
    if expected is not None and len(out)!=expected:
        fail(path.name,f'期望 {expected} 行，实际 {len(out)}')
    return out

def check_masks_and_totals(case, rows, summary):
    counters=Counter(); totals=Counter(); run=0; longest=0
    for idx,r in enumerate(rows,1):
        where=f'timeline.csv.gz case={case} slice={idx}'
        mask=0
        for cpu in range(4):
            vals=[integer(r,k,where) for k in (f'cpu{cpu}_inst',f'cpu{cpu}_cycles',f'base_cpu{cpu}_inst',f'base_cpu{cpu}_cycles')]
            i,c,bi,bc=vals
            if i<0 or c<=0 or bi<=0 or bc<=0: fail(where,f'CPU{cpu} 指令/周期无效 {vals}')
            if 10*i*bc<9*bi*c: mask|=1<<cpu
            for key,value in zip((f'cpu{cpu}_inst',f'cpu{cpu}_cycles',f'base_cpu{cpu}_inst',f'base_cpu{cpu}_cycles'),vals): totals[key]+=value
            counters[f'low{cpu}']+=bool(mask & (1<<cpu))
        raw=field(r,'mask',where)
        if len(raw)!=1 or raw not in '0123456789abcdefABCDEF': fail(where,f'无效 mask {raw!r}')
        if int(raw,16)!=mask: fail(where,f'mask={raw} 重算={mask:x}')
        check_int(r,'low',int(bool(mask)),where)
        counters['low_slices']+=bool(mask)
        counters['low_core_slices']+=mask.bit_count()
        run=run+1 if mask else 0; longest=max(longest,run)
        for k in ('npu0','npu1','isp_loss','display_loss','slots','grants','blocked','npu0_requests','npu1_requests'):
            v=integer(r,k,where)
            if v<0: fail(where,f'{k} 负值')
            totals[k]+=v
        if integer(r,'grants',where)>integer(r,'slots',where): fail(where,'grants 大于 slots')
        counters['gate_windows']+=integer(r,'gate',where)
        counters['pulses']+=integer(r,'pulse',where)
    counters['longest_low_slices']=longest
    where=f'summary.csv case={case}'
    if not summary: return totals,counters
    for k in ('low_slices','low_core_slices','longest_low_slices','low0','low1','low2','low3'):
        if k in summary and summary[k]!='': check_int(summary,k,counters[k],where)
    for k in ('gate_windows','pulses'):
        if k in summary and summary[k]!='': check_int(summary,k,counters[k],where)
    mapping={'npu0':'npu0_tiles','npu1':'npu1_tiles','isp_loss':'isp_loss','display_loss':'display_loss','slots':'slots','grants':'grants','npu0_requests':'npu0_requests','npu1_requests':'npu1_requests'}
    for src,dst in mapping.items():
        if dst in summary and summary[dst]!='': check_int(summary,dst,totals[src],where)
    if summary.get('tiles','')!='': check_int(summary,'tiles',totals['npu0']+totals['npu1'],where)
    cpu_pass=True
    for cpu in range(4):
        i=totals[f'cpu{cpu}_inst'];c=totals[f'cpu{cpu}_cycles'];bi=totals[f'base_cpu{cpu}_inst'];bc=totals[f'base_cpu{cpu}_cycles']
        cpu_pass &= 10*i*bc>=9*bi*c
        for name in (f'cpu{cpu}_inst',f'cpu{cpu}_cycles',f'base_cpu{cpu}_inst',f'base_cpu{cpu}_cycles'):
            if summary.get(name,'')!='': check_int(summary,name,totals[name],where)
        ratio=Fraction(i*bc,c*bi)
        if summary.get(f'cpu{cpu}_ratio','')!='': check_float(summary,f'cpu{cpu}_ratio',ratio,where)
    if summary.get('role')!='U':
        media_pass=totals['isp_loss']==0 and totals['display_loss']==0
        expected=int(cpu_pass and media_pass and counters['low_slices']<=40)
        check_int(summary,'pass40',expected,where)
        for k,val in (('cpu_pass',cpu_pass),('media_pass',media_pass)):
            if summary.get(k,'')!='': check_int(summary,k,int(val),where)
    return totals,counters

def check_control(case,role,rows):
    if role not in ('U','F40','F42','P40','PS40','RR40','Once40','shift100','shift198'):
        fail(case,f'未知角色 {role}')
    gate=0; lastpulse=None; buckets=Counter()
    for j,r in enumerate(rows,1):
        where=f'timeline.csv.gz case={case} slice={j}'
        actual_gate=integer(r,'gate',where);actual_pulse=integer(r,'pulse',where);period=integer(r,'period',where)
        if actual_gate not in (0,1) or actual_pulse not in (0,1): fail(where,'gate/pulse 非布尔')
        p=fraction(r,'P',where);s=fraction(r,'S',where)
        if p is not None and not 0<=p<=1: fail(where,f'P 超出范围: {p}')
        if s is not None and s<0: fail(where,f'S 为负: {s}')
        if role=='RR40': gate=1
        elif role in ('P40','PS40') and j>=6 and p is not None: gate=int(p>Fraction(17,20))
        elif role=='Once40' and j==6 and p is not None: gate=int(p>Fraction(17,20))
        if role not in ('shift100','shift198') and actual_gate!=gate: fail(where,f'门控={actual_gate} 规则={gate}, P={p}')
        pulse=0
        if role=='PS40' and j>=6:
            bucket=(j-6)//10
            eligible=buckets[bucket]==0 and (lastpulse is None or j-lastpulse>=5)
            pulse=int(s is not None and s>Fraction(28,25) and eligible)
            if pulse: buckets[bucket]+=1;lastpulse=j
        if actual_pulse!=pulse: fail(where,f'减速={actual_pulse} 规则={pulse}, S={s}')
        base=24 if role=='U' else 42 if role=='F42' else 40
        if period!=base+pulse: fail(where,f'period={period} 规则={base+pulse}')

def main(root):
    root=Path(root)
    manifest=index_rows(root/'manifest.csv',244)
    summary=index_rows(root/'summary.csv',244)
    bcomp=index_rows(root/'b_compare.csv',12)
    groups=Counter(r.get('group') for r in manifest.values())
    if groups!=Counter({'A':24,'B':8,'C':100,'D':112}): fail('manifest.csv',f'分组数量错误 {dict(groups)}')
    if set(manifest)!=set(summary):
        fail('summary.csv',f'与 manifest case 不一致 missing={sorted(set(manifest)-set(summary))[:5]} extra={sorted(set(summary)-set(manifest))[:5]}')
    for c,m in manifest.items():
        for k in ('input','group','role'):
            if field(m,k,f'manifest {c}')!=field(summary[c],k,f'summary {c}'): fail(c,f'{k} 与 manifest 不一致')
        old_base=field(m,'base_case',f'manifest {c}')
        expected_base=('B-'+old_base if m['group']=='B' else old_base)
        if field(summary[c],'base_case',f'summary {c}')!=expected_base:
            fail(c,f'base_case 与 manifest 历史别名不一致，期待 {expected_base}')
    references={c:r for c,r in bcomp.items() if r['role']=='P40'}
    if len(references)!=4: fail('b_compare.csv','需要四个历史 P40')
    combined=dict(summary)
    for c,r in bcomp.items():
        if c in combined:
            for k in ('input','role','low_slices','pass40','npu0_tiles','npu1_tiles'):
                if field(r,k,c)!=field(combined[c],k,c): fail(c,f'b_compare 与 summary 的 {k} 不同')
        else: combined[c]=r
    bycase=defaultdict(dict)
    for line,r in read_csv(root/'timeline.csv.gz',True):
        c=field(r,'case',f'timeline.csv.gz:{line}')
        j=integer(r,'slice',f'timeline.csv.gz:{line}')
        if not 1<=j<=400 or j in bycase[c]: fail(f'timeline.csv.gz:{line}',f'非法或重复 case={c} slice={j}')
        bycase[c][j]=r
    old_u={r.get('base_case','') for r in references.values()}
    if '' in old_u or len(old_u)!=4: fail('b_compare.csv','四个历史 U 的 base_case 缺失或重复')
    expected=set(summary)|set(references)|old_u
    if set(bycase)!=expected:
        fail('timeline.csv.gz',f'case 集不符 missing={sorted(expected-set(bycase))[:8]} extra={sorted(set(bycase)-expected)[:8]}')
    for case in sorted(bycase):
        slices=bycase[case]
        if set(slices)!=set(range(1,401)): fail(case,'没有完整 400 段')
        rows=[slices[j] for j in range(1,401)]
        sr=combined.get(case)
        role=sr['role'] if sr else 'U'
        check_masks_and_totals(case,rows,sr)
        check_control(case,role,rows)
        base=sr.get('base_case','') if sr else case
        if not base or base not in bycase: fail(case,f'缺配对 U: {base}')
        for j,r in enumerate(rows,1):
            u=bycase[base][j]
            for cpu in range(4):
                for n in ('inst','cycles'):
                    if integer(r,f'base_cpu{cpu}_{n}',case)!=integer(u,f'cpu{cpu}_{n}',base):
                        fail(f'{case} slice={j}',f'CPU{cpu} {n} 与 U={base} 不一致')
    for ref,r in references.items():
        bits=[integer(bycase[ref][j],'gate',ref) for j in range(1,401)]
        for shift in (100,198):
            case=r['input']+f'-shift{shift}'
            if case not in bycase: fail(ref,f'缺少错时角色 {case}')
            expected_bits=bits[:5]+bits[400-shift:]+bits[5:400-shift]
            observed=[integer(bycase[case][j],'gate',case) for j in range(1,401)]
            if expected_bits!=observed:
                j=next(i+1 for i,(a,b) in enumerate(zip(expected_bits,observed)) if a!=b)
                fail(case,f'错时位图不一致 slice={j}, expected={expected_bits[j-1]} actual={observed[j-1]}')
    print(f'PASS manifest={len(manifest)} summary={len(summary)} timeline_cases={len(bycase)} windows={len(bycase)*400} b_compare={len(bcomp)}')
    print('PASS 原始整数低窗/掩码/全窗比例/联合判定、配对 U、设备汇总、P/S 决策及预算、B 位图移位')
    print('LIMIT P/S 作为输入记录核验执行规则；本薄表缺逐源 bank 和逐核目标等待，不能独立重算原始 P/S 或核验响应、最长停顿与视频到期。')

def self_test():
    rows=[]
    for j in range(1,401):
        pulse=int(j in (6,16))
        r=dict(slice=str(j),gate=str(int(j>=6)),pulse=str(pulse),period=str(40+pulse),
               P=('0.9' if j>=6 else ''),S=('1.2' if j in (6,7,16) else ''),mask='0',low='0')
        for key in ('npu0','npu1','isp_loss','display_loss','slots','grants','blocked','npu0_requests','npu1_requests'): r[key]='0'
        for cpu in range(4):
            for prefix in ('','base_'):
                r[f'{prefix}cpu{cpu}_inst']='100'
                r[f'{prefix}cpu{cpu}_cycles']='100'
        rows.append(r)
    check_control('synthetic','PS40',rows)
    check_masks_and_totals('synthetic',rows,None)
    rows[0]['cpu0_inst']='90';rows[0]['mask']='0'
    check_masks_and_totals('synthetic',rows,None)  # exact equality is not low
    rows[0]['cpu0_inst']='89'
    try: check_masks_and_totals('synthetic',rows,None)
    except AuditError: pass
    else: raise AssertionError('incorrect mask accepted')
    print('SELF_TEST_OK 整数阈值等号、错误掩码、门控与预算；仅内存数据')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description='独立、只读核对 5.6 轻量表')
    parser.add_argument('root',nargs='?',help='解包后的数据根目录')
    parser.add_argument('--self-test',action='store_true',help='仅用内存合成记录验证基本规则')
    args=parser.parse_args()
    if not args.root and not args.self_test: parser.error('需要 root 或 --self-test')
    try:
        if args.self_test: self_test()
        else: main(args.root)
    except (AuditError,OSError,UnicodeError,csv.Error) as exc:
        print('FAIL '+str(exc),file=sys.stderr);sys.exit(1)
