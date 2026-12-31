"""Reconcile the PC's independent audit with the original stage receipts and measured results."""
from checks import *
from datetime import datetime
import re
from catalog import RECEIPTS

def valid_digest(text):
    require(re.fullmatch('[0-9a-f]{64}',text),'invalid SHA-256',text)

def stage_data(name):
    records=indexed(load('seal/'+name+'.csv'),'stage')
    require(set(records)==set(RECEIPTS),name)
    return records

def compare_counts(row,**expected):
    for k,x in expected.items():
        require(str(x)==row[k],row.get('stage',''),k,row[k],x)

def reconcile():
    heads=stage_data('core_summary')
    hardware=stage_data('hardware_audit')
    raw=stage_data('raw_checks')
    proof=stage_data('launch_proof')
    source=stage_data('source_versions')
    tables=stage_data('table_proof')
    roles=group(load(OUT/'各例原件与分母位置.csv'),'stage')
    starts=group(load(OUT/'启动记录索引.csv'),'batch')
    measured=group(load(OUT/'混跑逐例总表.csv'),'stage')
    result=[]
    for s in RECEIPTS:
        rt=roles[s];launch=starts[s];h=hardware[s];src=source[s]
        excluded=[r for r in launch if r['used']=='0']
        keep=[r for r in launch if r['used']=='1']
        missing=[r for r in launch if r['exit_code']!='0']
        compare_counts(proof[s],launches=len(launch),selected=len(keep),
                       selected_bytes=sum(int(v['stats_bytes']) for v in keep))
        require(not any(int(r['exit_code']) for r in keep))
        for k in ('original_files','dependency_files','checks','gzip_files','gzip_raw_bytes'):
            require(int(raw[s][k])>0,s,k)
        require(int(raw[s]['errors'])==0 and int(raw[s]['original_files'])>=len(keep)*2)
        require(int(tables[s]['missing'])==int(tables[s]['mismatches'])==0 and tables[s]['tables']==tables[s]['checked'])
        compare_counts(src,commands=len(launch),version='25.1.0.1',source_commit='c8222cc67a399bfc01e8658dd14b30d5bfd634f9',note='expected')
        valid_digest(src['binary_sha256'])
        require(int(src['binary_bytes'])>0 and src['binary'].endswith('/gem5.opt'))
        main=measured.get(s,[])
        spec=load(s+('/summary_compact.csv' if s=='43A' else '/summary.csv'))
        require(set(indexed(spec,'case'))==set(indexed(rt,'case')))
        field=heads[s]['pass_field']
        if s=='43A':
            require(not field)
            mixed=[r for r in spec if r['kind']=='pulse']
            base=[r for r in spec if r['kind']=='baseline']
            support=[r for r in spec if r['kind'] in ('smoke','regression')]
            passed=''
            require(len(main)==0 and len(mixed)==6)
        else:
            require(field in ('quality_pass','joint_pass') and all(r[field] in ('','0','1') for r in spec))
            mixed=[r for r in spec if r[field]!='']
            base=[r for r in spec if r[field]=='']
            support=[]
            passed=sum(int(r[field]) for r in mixed)
        require(len(mixed)+len(base)+len(support)==len(spec))
        reused=sum(int(r['reused']) for r in rt)
        compare_counts(heads[s],summary_rows=len(spec),mixed_rows=len(mixed),baseline_rows=len(base),
            support_rows=len(support),reused_or_alias_rows=reused,joint_pass=passed,
            media_loss_cases=sum(bool(int(r['isp_loss'])+int(r['display_loss'])) for r in spec))
        accepted=indexed(keep,'case')
        fresh=[r for r in mixed if r['case'] in accepted]
        require(s=='43A' or set(indexed(fresh,'case'))==set(indexed(main,'case')))
        require(len(spec)-reused<=len(keep))
        # CPU-only is a configuration grouping. It includes some calibrations and short probes.
        require(int(h['cpu_only'])+int(h['support'])+len(fresh)==len(keep),s)
        rates={int(r['video_hz']) for r in main} if main else {75}
        fps='/'.join(str(x) for x in sorted(rates))
        periods={int(r['mode'][5:]) for r in main if r['mode'].startswith('fixed')}|{24}
        roi={int(r['ms'])*1000 for r in main} if main else {10000}
        require(roi=={int(float(h['roi_us']))})
        compare_counts(h,runs=len(launch),main_mixed=len(fresh),excluded=len(excluded),
            config_missing=len(missing),mixed_notes=0,cores=4,clock_ps='1000|1000|1000|1000',line_bytes=64,
            l2_bytes=262144,channels=1,cycles0=256,cycles1=256,ring0=64,ring1=64,flight0=8,flight1=8,
            isp_fps=fps,display_fps=fps,rt='true',period='/'.join(str(x) for x in sorted(periods)))
        result.append(dict(stage=s,launches=len(launch),admitted=len(keep),excluded=len(excluded),
            config_missing=len(missing),hardware_mixed=len(fresh),scored_new=len(main),
            summary_roles=len(rt),reused_in_summary=reused,unscored_support=len(keep)-len(main),
            primary_pass_new=sum(int(r['primary']) for r in main),short_and_primary_new=sum(int(r['with_short']) for r in main),
            short_budget_segments=int(float(h['roi_us']))//1000 if main else '',
            raw_claims=int(raw[s]['checks']),file_errors=int(raw[s]['errors']),tables=int(tables[s]['checked']),
            rows=int(tables[s]['rows']),selected_stats_bytes=int(proof[s]['selected_bytes']),
            binary_sha256=src['binary_sha256'],launch_signature=proof[s]['selected_sha256'],
            table_signature=tables[s]['table_sha256']))
    for name,expect in dict(launches=930,admitted=921,excluded=9,hardware_mixed=802,scored_new=796,summary_roles=926,
                reused_in_summary=58,primary_pass_new=596,short_and_primary_new=329,raw_claims=47634,
                file_errors=0,tables=227,rows=46146,selected_stats_bytes=199391235646).items():
        require(sum(r[name] for r in result)==expect,name)
    require(len({r['binary_sha256'] for r in result})==3)
    emit('终验双机批次核对.csv',result)
    print('PC checks reconciled with local inputs: 11 hardware, version and receipt groups. 802 mixed, 796 scored.')
    return result

def reruns():
    target={('41','p500-fixed28'),('43C','D5-hybrid'),('44B','HDn-b0-t1500'),
            ('44C','e75HDn-active'),('44C','e75HDn-bank')}
    rows=indexed(load('seal/recheck.csv'),'stage','case')
    require(set(rows)==target)
    scores=indexed(load(OUT/'混跑逐例总表.csv'),'stage','case')
    starts=indexed(load(OUT/'启动记录索引.csv'),'pc_relative')
    out=[]
    for key,r in sorted(rows.items()):
        m=scores[key]
        measured=starts[m['pc_path']]
        require(datetime.fromisoformat(measured['end_bjt'])<datetime.fromisoformat(r['started'])<datetime.fromisoformat(r['ended']))
        require(r['exit']=='0' and r['pass']=='1' and r['snapshots']==m['slices'])
        require(int(r['cwd_fields'])==4)
        diff=[k for k in r if k.endswith('_diff') or k=='differences']
        require(len(diff)==11 and all(int(r[k])==0 for k in diff),key,diff)
        require(set(r['gap_keys'].split('|'))=={f'system.npu{i}.longestNoProgress' for i in (0,1)})
        points=[int(v) for k,v in r.items() if k.endswith('_values')]
        require(len(points)==6 and min(points)>0 and int(r['observed_lines'])>0)
        out.append(dict(stage=key[0],case=key[1],original=m['pc_path'],original_stats_sha256=m['stats_sha256'],
                   new_attempt=r['attempt'],new_start=r['started'],new_end=r['ended'],snapshots=int(r['snapshots']),
                   original_primary=m['primary'],original_low=m['low'],original_tiles0=m['tiles0'],original_tiles1=m['tiles1'],
                   original_gap0_us=m['gap0_us'],original_gap1_us=m['gap1_us'],
                   config_path_fields=r['cwd_fields'],reported_differences=r['differences'],matched=r['pass']))
    require(sum(x['snapshots'] for x in out)==1700)
    emit('五例独立重现对应关系.csv',out)
    print('Five separate re-execution receipts linked to original 1,700 snapshots; no metric differences reported.')
    return out

def volumes():
    archive=indexed(load('seal/packages.csv'),'file')
    full={'original-'+s+'.zip' for s in list(RECEIPTS)+['shared','replay','supplement']}
    require(set(archive)==full|{'repro-light.zip'})
    for f,r in archive.items():
        valid_digest(r['sha256'])
        require(r['verified']=='pass' and r['kind']==('full' if f in full else 'light'))
        require(int(r['bytes'])>0 and int(r['entries'])>1)
    for k,n in (('bytes',25274769201),('entries',22010)):
        require(sum(int(archive[f][k]) for f in full)==n,k)
    compare_counts(archive['repro-light.zip'],entries=19580,bytes=254610433,
                   sha256='619886ee80c83ce88fd110fdbe993f24bde5457bb5b4e044470f9d9500e41ff6')
    coverage=load('seal/full_join.csv')
    require(len(coverage)==1)
    compare_counts(coverage[0],archived_and_matched=20626,missing=0,mismatched=0)
    require(len(archive)==len({r['sha256'] for r in archive.values()}))
    print('PC archive evidence: 14 full volumes, one light ZIP, 20,626 file links, zero missing or different.')

def run():
    require(set(r['file'] for r in load('seal/csv_fingerprints.csv'))==
        {p.name for p in (IN/'seal').glob('*.csv') if p.name!='csv_fingerprints.csv'})
    reconcile()
    reruns()
    volumes()

if __name__=='__main__':run()
