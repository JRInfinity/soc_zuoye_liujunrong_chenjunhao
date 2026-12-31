"""Compare the numerical threshold to the old floating point ratios.

The official test is per-CPU IPC over the whole window plus both streams.
Counts of short intervals are diagnostics. A core exactly at 9/10 is not
below the bound. Retain original reports, including their rounding artifacts.
"""
from collections import Counter,defaultdict
from auditlib import DATA,read,keyed,write,eq

F='dram_thresholds.csv'
G='dram_discrepancies.csv'
KEY=('stage','case')


def integer_pair(r):
    a,b,c,d=(int(r[k]) for k in ('inst','cycles','base_inst','base_cycles'))
    assert min(a,b,c,d)>0 and b==d==100_000
    numerator,denominator=a*d,c*b
    # The accepted old implementation divided the per-core IPCs as floats.
    exact=10*numerator<9*denominator
    at_bound=10*numerator==9*denominator
    legacy=(a/b)/(c/d)<0.90
    assert at_bound and not exact and legacy
    i=int(str(r['cpu']).removeprefix('cpu'))
    assert 0<=i<4
    return i


def statistics(seq):
    per=[sum(1 for x in seq if x & (1<<i)) for i in range(4)]
    nonzero=sum(bool(x) for x in seq)
    core=sum(x.bit_count() for x in seq)
    assert sum(per)==core and max(per)<=nonzero<=core<=4*nonzero
    return nonzero,core,per


def exact_table():
    if (DATA/F).exists():return keyed(F,KEY)
    if (DATA/'dram_masks.csv').exists():return keyed('dram_masks.csv',KEY)
    return {}


def overlay(stage,rows):
    """Only substitute exact low-event counts for analytical tables, never change the inputs."""
    ref=exact_table()
    for r in rows:
        if (stage,r['case']) not in ref:continue
        q=ref[stage,r['case']]
        for field in ('low_slices','low_core_slices'):
            r.setdefault('old_'+field,r[field])
            if 'old_'+field in q:assert int(q['old_'+field])==int(r['old_'+field])
            r[field]=q[field]
    return rows


def adjust(items):
    a=exact_table()
    if (DATA/F).exists():assert len(items)==len(a)
    for r in items:
        if (r['stage'],r['case']) not in a:continue
        q=a[r['stage'],r['case']]
        for field in ('low_slices','low_core_slices'):
            if 'old_'+field in q:assert int(q['old_'+field])==r[field]
            r['old_'+field]=r[field]
            r[field]=int(q[field])
        if 'pass_before' in q:assert int(q['pass_before'])==int(q['pass_after'])==int(r['ok']=='通过')
    return items


def changes96():
    changes=defaultdict(dict)
    name='dram_ties96.csv' if (DATA/'dram_ties96.csv').is_file() else G
    if (DATA/name).is_file():
        for r in read(name):
            i=integer_pair(r)
            if 'strict_low' in r:assert r['strict_low']=='0' and r['archived_float_low']=='1'
            key=r['stage'],r['case']
            where=int(r['slice']),i
            assert where not in changes[key]
            changes[key][where]=r
    return changes


def prior_mask(values,changes):
    old=values[:]
    for j,i in changes:
        assert not values[j-1] & (1<<i) and 0<j<=len(values)
        old[j-1]|=1<<i
    return old


def audit():
    from catalog import all_items
    catalog={(q['stage'],q['case']):q for q in all_items(raw=True)}
    table=keyed(F,KEY)
    short=keyed('dram_masks.csv',KEY)
    ties96=changes96()
    assert table.keys()==catalog.keys() and len(table)==247
    assert set(short)<=set(table) and len(short)==96
    edits=defaultdict(dict)
    long=keyed('s4b_results.csv',('case','window'))
    segments68=keyed('dram_threshold_long_PC.csv',('case','window'))
    assert len(segments68)==24 and set(segments68)==set(long)
    before_total=after_total=tie_count=0
    total_seg=0
    for e in read(G):
        i=integer_pair(e)
        j=int(e['slice'])
        key=e['stage'],e['case']
        assert key in table and 1<=j<=int(table[key]['segments'])
        assert (j,i) not in edits[key]
        edits[key][j,i]=e
    results=[]
    sums=defaultdict(Counter)
    masks={}
    old_masks={}
    for key,d in table.items():
        desc=catalog[key]
        v=[int(c,16) for c in d['low_mask']]
        k=int(d['segments'])
        assert k==len(v)==10*desc['ms']
        total_seg+=k
        prev=prior_mask(v,edits.get(key,{}))
        masks[key]=v
        old_masks[key]=prev
        if key in short:
            r=short[key]
            assert r['low_mask'].lower()==d['low_mask'].lower(),key
            if (DATA/'dram_ties96.csv').exists():
                assert set(edits.get(key,{}))==set(ties96.get(key,{})),key
                for where,q in edits.get(key,{}).items():
                    for field in ('inst','cycles','base_inst','base_cycles'):
                        assert int(q[field])==int(ties96[key][where][field])
        for (j,i),e in edits.get(key,{}).items():
            assert int(e['old_mask'],16)==prev[j-1] and int(e['new_mask'],16)==v[j-1]
            assert int(e['other_core_already_low'])==int(v[j-1]!=0)
            assert float(e['old_ratio'])==(int(e['inst'])/int(e['cycles']))/(int(e['base_inst'])/int(e['base_cycles']))
        a,b,c=statistics(v)
        x,y,z=statistics(prev)
        assert (a,b)==(int(d['low_slices']),int(d['low_core_slices']))
        assert (x,y)==(int(d['old_low_slices']),int(d['old_low_core_slices']))
        assert (x,y)==(desc['low_slices'],desc['low_core_slices'])
        assert all(c[i]==int(d[f'low{i}']) for i in range(4))
        ties=int(d['equal_core_slices'])
        assert 0<=x-a<=y-b==len(edits.get(key,{}))<=ties
        assert int(d['pass_before'])==int(d['pass_after'])==int(desc['ok']=='通过')
        if key[0]=='4B':
            for window,start,stop in [('first34',0,340),('last34',340,680),('full68',0,680)]:
                cut=prev[start:stop]
                l=long[key[1],window]
                assert statistics(cut)[:2]==(int(l['low_slices']),int(l['low_core_slices']))
                m=segments68[key[1],window]
                assert (int(m['begin_slice']),int(m['end_slice']),int(m['segments']))==(start+1,stop,stop-start)
                assert int(m['baseline_prefix_exact'])==int(m['mixed_prefix_exact'])==1
                assert m['baseline']=='stage4b-cpu-only-68ms'
                assert int(m['pass_before'])==int(m['pass_after'])==int(l['passes'])
                assert (m['old_low_slices'],m['old_low_core_slices'])==(l['low_slices'],l['low_core_slices'])
                assert statistics(v[start:stop])==(int(m['low_slices']),int(m['low_core_slices']),[int(m[f'low{i}']) for i in range(4)])
        row=dict(stage=d['stage'],case=d['case'],segments=k,equal_core_slices=ties,
                 archived_low_slices=x,exact_low_slices=a,removed_low_slices=x-a,
                 archived_low_core_slices=y,exact_low_core_slices=b,removed_core_slices=y-b,
                 **{f'exact_cpu{i}':c[i] for i in range(4)},**{f'archived_cpu{i}':z[i] for i in range(4)},
                 pass_before=int(d['pass_before']),pass_after=int(d['pass_after']))
        results.append(row)
        sums[key[0]].update({f:v for f,v in row.items() if isinstance(v,int)})
        sums[key[0]].update(dict(cases=1,changed_case_count=int(y!=b),changed_segment_count=int(x!=a)))
        before_total+=y
        after_total+=b
        tie_count+=ties
    assert total_seg==340*247+8*340
    assert before_total-after_total==len(read(G))<=tie_count
    overview=keyed('dram_threshold_audit_PC.csv',('stage',))
    assert list(overview)==list(sums)
    assert [k[0] for k in catalog]==[k[0] for k in table]
    for s,rec in overview.items():
        q=sums[s]
        assert int(rec['runs'])==int(rec['historic_reproduced'])==q['cases']
        assert int(rec['slices'])==q['segments']
        assert int(rec['pass_changed'])==0
        assert int(rec['pass_before'])==q['pass_before'] and int(rec['pass_after'])==q['pass_after']
        for a,b in [('equal_core_slices','equal_core_slices'),('changed_core_slices','removed_core_slices'),
                    ('changed_low_slices','removed_low_slices'),('cases_with_changed_core_slices','changed_case_count'),
                    ('cases_with_changed_low_slices','changed_segment_count')]:
            assert int(rec[a])==q[b],(s,a,b)
        pairs={a:int(n) for a,n in (k.rsplit(':',1) for k in rec['baseline_cases'].split('|'))}
        assert sum(pairs.values())==int(rec['runs'])
        available=Counter(q['baseline_case'] for k,q in short.items() if k[0]==s)
        assert not (available-Counter(pairs))
        if s=='4B':assert pairs=={'stage4b-cpu-only-68ms':8}
    cardinality,=read('dram_expected_totals.csv')
    check_totals=dict(mixed_cases=len(table),mixed_cpu_segments=total_seg,
                      baseline_segments=340*(len({r['baseline_case'] for r in short.values()})+2),
                      exact_equal_core_segments=tie_count,changed_bits=before_total-after_total,
                      changed_segment_flags=sum(q['removed_low_slices'] for q in results),
                      cases_with_changed_bits=sum(q['changed_case_count'] for q in sums.values()),
                      cases_with_changed_segment_counts=sum(q['changed_segment_count'] for q in sums.values()),
                      passed_before=sum(q['pass_before'] for q in results),
                      passed_after=sum(q['pass_after'] for q in results),
                      changed_passes=sum(q['pass_before']!=q['pass_after'] for q in results))
    for k,n in check_totals.items():assert int(cardinality[k])==n,(k,n)
    for label,sample in keyed('s3b_sample.csv').items():
        assert [int(v,16) for v in sample['low_mask']]==old_masks['3B',label]
    for case,window in long:
        if window=='full68':
            assert masks['4B',case][:340]==masks['3',case]
    for row in read('s3b_results.csv'):
        if row['control']=='self':
            earlier=('3' if row['scope']=='development' else '4A',row['source_case'])
            assert masks['3B',row['case']]==masks[earlier]
    for r in read('switch_regression.csv'):
        assert masks['4E',r['case']]==masks['4C',r['reference']]
    write('control_exact_90.csv',results)
    write('control_exact_90_by_stage.csv',[dict(stage=s,**c) for s,c in sums.items()])
    print('IPC thresholds:',len(table),'windows,',total_seg,'segments,',tie_count,'exact ties,',
          before_total-after_total,'corrected CPU-segments,',sum(q['removed_low_slices'] for q in results),'corrected segments')
    return results


def delivered():
    from auditlib import sha
    manifest=keyed('dram_export_receipt.csv',('file',))
    assert set(manifest)=={'thresholds.csv','sources.csv','ingress.csv'}
    for name,r in manifest.items():
        path=DATA/('dram_'+name)
        raw=path.read_bytes().replace(b'\r\n',b'\n')
        assert int(r['rows'])==len(read(path.name))
        assert int(r['bytes'])==len(raw) and r['sha256']==sha(raw),name
    print('Three 2F source exports matched the original SHA-256 fingerprints.')
    return len(manifest)


if __name__=='__main__':
    if not __debug__:raise RuntimeError('No -O')
    audit()
    delivered()
