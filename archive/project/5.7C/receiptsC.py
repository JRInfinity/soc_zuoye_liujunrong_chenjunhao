"""Final reconciliation of online, score, hardware, anchor and process checks."""
import csv,json,sys,hashlib,gzip
from pathlib import Path
from collections import Counter,defaultdict
from fractions import Fraction as Q
from statistics import median
R=Path(__file__).resolve().parent
T=R/'tables'
def read(p):
    with (R/p).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def tab(name,lines):
    with (T/(name+'.csv')).open('w',newline='',encoding='utf8') as f:
        w=csv.DictWriter(f,list(lines[0]),lineterminator='\n');w.writeheader();w.writerows(lines)
def ind(p):return {x['case']:x for x in read(p)}
def num(rows,key):return sum(int(q[key]) for q in rows)
out=[]
def proof(note,n,expected):
    assert n==expected,(note,n,expected)
    out.append(dict(check=note,actual=n,expected=expected,status='PASS'))
summary=ind('tables/summary.csv');mains=ind('cases.csv');attempts=read('tables/attempts.csv')
raw=read('tables/raw_files.csv');records=ind('tables/trace_checks.csv')
proof('main_runs',len(summary),192);proof('new_denominators',sum(q['role']=='U' for q in summary.values()),32)
proof('main_mixed',sum(q['role']!='U' for q in summary.values()),160)
proof('regression_runs',sum(a['kind']=='regression' for a in attempts),7)
proof('accepted_processes',num(attempts,'selected'),199)
proof('prelaunch_no_pid',len(list((R/'runs').glob('*/attempt-*/PRELAUNCH.txt'))),7)
proof('nonzero_simulator_exit',sum(a['exit']!='0' for a in attempts),0)
proof('decoded_raw_matches',num(raw,'compared_receipt'),num(attempts,'raw_checked'))
proof('stats_sha256',sum(f['raw_file']=='stats.txt' and f['compared_receipt']=='1' for f in raw),199)
proof('indexed_attempt_files',len(raw),num(attempts,'files'))
proof('raw_physical_address_traces',sum(z['passed'] in ('1','True') for z in records.values()),199)
proof('mapping_decode_errors',num(records.values(),'decode_errors'),0)
proof('schedule_bin_mismatches',num(records.values(),'snapshot_mismatches'),0)
reg=read('reviewC/regression-01/regression.csv')
proof('old_fields_checked',num(reg,'fields_checked'),522067);proof('regression_differences',num(reg,'mismatches'),0)
combined=read('reviewC/combined/status.csv')[0]
proof('secondary_windows',int(combined['windows']),76800)
proof('score_differences',int(combined['score_mismatches']),0)
cross=read('reviewC/crosscheck/status.csv')[0]
proof('crosscheck_mismatches',int(cross['mismatches']),0)
proof('crosscheck_windows',int(cross['windows_compared']),76800)
proof('crosscheck_decision_boundaries',int(cross['action_points_compared']),75840)
proof('frequency_negative_pairs',len(read('tables/negative.csv')),10)
proof('frequency_negative_differences',num(read('tables/negative.csv'),'differences'),0)
proof('same_width_pairs',num(read('tables/identical_widths.csv'),'counters_equal'),len(read('tables/identical_widths.csv')))
proof('same_width_differences',sum(q['counters_equal']!='1' for q in read('tables/identical_widths.csv')),0)
proof('old_frozen_sources',sum(r['current']==r['original'] for r in read('tables/frozen_code.csv')),10)
proof('paired_joint_comparisons',len(read('tables/pairs_full.csv')),128)
dual=ind('tables/dual.csv')
hits=Counter()
with gzip.open(T/'windows.csv.gz','rt',encoding='utf8') as f:
    for r in csv.DictReader(f):
        if r['case'] in dual and int(r['slice'])>5:
            hits[r['case']]+=int((int(r['matched'])&5)==5)
proof('multi_match_differences',sum(int(hits[k])!=int(q['both']) for k,q in dual.items()),0)
proof('multi_role_count',len(dual),40)
edge=[]
def opened(d,name):
    if (d/name).exists():return (d/name).open()
    return gzip.open(d/(name+'.gz'),'rt')
for a in attempts:
    d=R/a['path']
    with opened(d,'edges.jsonl') as f:edges={e[0]:e for e in map(json.loads,f) if e[0]%100==0}
    with opened(d,'openings.jsonl') as f:openings=dict(map(json.loads,f))
    assert len(edges)==401 and len(openings)==400
    n=0
    for j,ss in openings.items():
        t,g,m,*_=edges[(j-1)*100]
        for i,h in enumerate(ss,1):
            x=[u-v for u,v in zip(h,g)]
            assert h[1]==m and h[0]==g[4]+(i-1)*40000 and x[6]==i==sum(x[7:10]) and sum(x[18:22])==x[7]
            assert min(x[6:])>=0 and x[9]==sum(x[14:16]);n+=1
    assert n==(0 if a['case'].endswith('-U') else 1600)
    edge.append(dict(case=a['case'],samples=n,warm_natural=edges[0][1][8],warm_blocked=edges[0][1][9],checked=1))
tab('first_slots',edge)
proof('first_slot_deltas',num(edge,'samples'),sum(not a['case'].endswith('-U') for a in attempts)*1600)
fig=read('statsC/final/per_case.csv')
masks=ind('tables/low_masks.csv')
for r in fig:
    c=r['case'];s=summary[c]
    assert r['low_slices']==s['low_slices'] and r['low_mask']==masks[c]['low_mask']
    if s['role']!='U':assert (r['pass40'],r['tiles0'],r['tiles1'])==(s['pass40'],s['npu0_tiles'],s['npu1_tiles'])
proof('plotter_mixed_roles',sum(r['role']!='U' for r in fig),160)
tab('acceptance',out)
print('PASS',len(out),'checks',num(attempts,'stats_bytes'),'native stats bytes',num(raw,'raw_bytes'),'all raw file bytes')
