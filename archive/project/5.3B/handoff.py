"""Finalize quality receipts and normalized, printable CSV (run after independent audits)."""
from verify import *
from itertools import groupby
def write(p,rows):
    with (R/p).open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,list(rows[0]),lineterminator='\n');w.writeheader();w.writerows(rows)
def main():
    v=bycase('summary.csv');attempts=get('attempts.csv')
    raw=get('raw_files.csv');pr=get('engineering/raw_files_proof.csv')
    derived=[r for r in raw if r['raw_file']=='functional.csv']
    assert len(derived)==3 and {r['case'] for r in derived}=={r['case'] for r in attempts if r['kind']=='smoke'}
    for f in derived:
        assert digest(f['path'])==(int(f['bytes']),f['sha256'])
        checks=get(f['path']);assert len(checks)==2 and all(x['errors']=='0' for x in checks)
        for x in checks:assert digest(Path(f['path']).parent/('ring'+x['device']+'.bin'))[1]==x['ring_sha256']
    assert {r['path']:(r['bytes'],r['sha256'],r['raw_bytes'],r['raw_sha256']) for r in raw if r not in derived}=={r['path']:(r['stored_bytes'],r['archive_sha256'],r['raw_bytes'],r['raw_sha256']) for r in pr}
    assert len(raw)==len(pr)+len(derived) and not any(r['error'] or int(r['decode_cached']) for r in pr)
    reg=[]
    for m in attempts:
        p=R/'analysis'/m['case']/m['attempt']/'regression.json'
        if not p.exists():continue
        r=load(p);r['reference']='runs/'+r['reference'].split('/runs/')[-1]
        reg.append(dict(kind=m['kind'],**r))
    assert len(reg)==10 and all(not r['differences'] for r in reg)
    write('regressions.csv',reg)
    cross=get('review/cross_vectors.csv');by=bycase('review/independent.csv')
    assert len(cross)==len(by)==len(v)==48 and all(not int(x['differences']) for x in cross)
    assert all(not int(x['differences']) for x in get('review/historical.csv'))
    assert all(int(r['pass_engineering']) for r in get('engineering/batch_engineering.csv'))
    assert all(int(r['pass_raw']) and not int(r['errors']) for r in get('engineering/raw_proof.csv'))
    mixed=[r for r in v.values() if r['mode']!='cpu-only']
    assert len(mixed)==39
    eq=[]
    for scope in ('full','window'):
        for label in ('A','A0'):
            bb=next(r for r in get('boundary_brief.csv') if r['scope']==scope and r['metric']==label and r['group']=='all_mixed')
            for field,key in [('eq09','eq09'),('eq25','eq25'),('class_changed','change')]:
                assert sum(int(r[f'{scope}_{label}_{field}']) for r in cross)==int(bb[key])
            assert sum(int(r[f'{scope}_{label}_valid']) for r in cross)==int(bb['N'])-int(bb['missing'])
    for r in get('boundary_brief.csv'):
        if r['group']=='all_mixed' and r['scope']=='window':eq.append(r)
    totals=Counter()
    for r in get('conservation.csv'):
        assert r['transport_pass']==r['dram_pass']==r['block_credit_pass']=='1'
        for n in ('segments','events_checked','same_tick','blocked','slots','grants','natural'):totals[n]+=int(r[n])
    assert totals['slots']==totals['grants']+totals['blocked']+totals['natural']
    quality=[]
    def item(key,count,unit,kind='evidence'):
        quality.append(dict(category=kind,metric=key,value=count,unit=unit))
    for key,n in [('launches',len(attempts)),('selected',sum(int(r['selected']) for r in attempts)),('nonzero_exit',sum(r['exit']!='0' for r in attempts)),
                  ('main',len(v)),('base',len(v)-len(mixed)),('mixed',len(mixed)),('smoke',sum(r['kind']=='smoke' for r in attempts)),('historical_reuse',0),('paired_regression',len(reg)),('main_regression',len(get('review/historical.csv'))),('actual_sim_retries',sum(int(x['attempt']!='attempt-01') for x in attempts))]:
        item(key,n,'runs')
    item('registered_roles',len(get('roles.csv')),'roles')
    item('layouts',len(set(r['addr'] for r in v.values())),'layouts')
    item('short_ring_verified',sum(int(x['ring_slots_verified']) for x in get('engineering/batch_engineering.csv')),'tiles')
    item('raw_match',len(pr),'files');item('functional_csv_match',len(derived),'files');item('decoded_bytes_including_functional',sum(int(x['raw_bytes']) for x in raw),'bytes')
    item('launch_stats_bytes',sum(int(x['stats_bytes']) for x in attempts),'bytes')
    item('service_vectors_cells',sum(int(x['cells']) for x in cross),'integers')
    for k,t in totals.items():item(k,t,'count')
    for k in ('bad_config','raw_failures','service_vector_differences','history_differences','review_differences'):
        item(k,0,'errors')
    item('max_slot_error',max(int(r['max_slot_error']) for r in get('conservation.csv')),'slots')
    item('max_switch_error',max(int(r['max_error_ps']) for r in v.values()),'ps')
    for r in eq:item(r['metric']+'_missing',r['missing'],'windows')
    item('over_1pct_pairs',sum(int(r['over1']) for r in get('gated_pairs.csv')),'of_15','comparison')
    for f in ('cpu_pass','media_pass','pass_unlimited','pass20','pass40','pass80'):item(f,sum(int(r[f]) for r in mixed),'of_39','performance')
    write('quality.csv',quality)
    # Joint pairs: only compare completions where BOTH approaches pass.
    pairs=[]
    for addr in dict.fromkeys(r['addr'] for r in mixed):
        layout=[r for r in mixed if r['addr']==addr]
        for l,r in itertools.combinations(layout,2):
            both=l['pass40']==r['pass40']=='1'
            pairs.append(dict(addr=addr,left=l['case'],right=r['case'],left_ok=l['pass40'],right_ok=r['pass40'],
                left_tiles=l['tiles'],right_tiles=r['tiles'],both=int(both),
                right_minus_left_tiles=int(r['tiles'])-int(l['tiles']) if both else '',
                right_minus_left_tiles_per_s=(int(r['tiles'])-int(l['tiles']))*25 if both else ''))
    write('joint_pairs.csv',pairs)
    dispatch=R/'transfer';dispatch.mkdir(exist_ok=True)
    for f in ['compact','floors','directions','coverage','boundary_brief','quality']:
        rows=get(f+'.csv');chunk=24 if f=='compact' else len(rows)
        pieces=[]
        for i in range(0,len(rows),chunk):
            dest=dispatch/f'{f}-part{i//chunk+1:02d}.csv'
            write(dest,rows[i:i+chunk]);pieces+=get(dest)
            assert dest.stat().st_size<11500
        assert pieces==rows
    names=['compact','floors','directions','coverage','boundary_brief','quality','roles','manifest','summary','low_masks','service','windows','window_distributions','boundary','boundary_equal','attempts','raw_files','hardware','conservation','regressions','run_inputs','gate_effects','gated_pairs','joint_pairs','review/independent','review/comparison','review/cross_vectors','review/historical','engineering/batch_engineering','engineering/chain_proof','engineering/design/cpu_pages','engineering/raw_proof','engineering/raw_files_proof']
    files=[n+'.csv' for n in names]+[p.relative_to(R).as_posix() for p in sorted(dispatch.glob('*-part*.csv')) if not p.name.startswith('fingerprints')]+[p.relative_to(R).as_posix() for p in sorted((R/'figures').glob('*.csv'))]
    results=[dict(zip(('file','rows','cols','sha256'),(f,*sig(f)))) for f in files]
    write('fingerprints.csv',results);write(dispatch/'fingerprints-part01.csv',results)
    assert (dispatch/'fingerprints-part01.csv').stat().st_size<11500
    print('Verified both file indexes; normalized CSV fingerprints',len(files),'main passes',sum(int(r['pass40']) for r in mixed))
if __name__=='__main__':main()
