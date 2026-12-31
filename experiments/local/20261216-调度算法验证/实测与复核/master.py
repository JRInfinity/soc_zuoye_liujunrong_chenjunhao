"""One record per scored physical simulation. Links for all aliases, no pooling across designs."""
from checks import *
from fractions import Fraction

def metrics(row,detail,denominator,masks):
    n=len(masks)
    require(n in (100,400))
    require(all(0<=v<16 for v in masks))
    low=sum(bool(v) for v in masks)
    lowcores=sum(v.bit_count() for v in masks)
    longest=max([len(list(t)) for k,t in it.groupby(masks,key=bool) if k],default=0)
    require(int(row['low_slices'])==low and int(row['low_core_slices'])==lowcores)
    if 'longest_low_slices' in row:require(longest==int(row['longest_low_slices']))
    counts={}
    ratios=[]
    for i in range(4):
        a,b=[int(detail[f'cpu{i}_{k}']) for k in ('inst','cycles')]
        u,v=[int(denominator[f'cpu{i}_{k}']) for k in ('inst','cycles')]
        require(min(a,b,u,v)>0 and b==v==n*100000)
        require(int(detail[f'base_cpu{i}_inst'])==u and int(detail[f'base_cpu{i}_cycles'])==v)
        ratio=Fraction(a*v,u*b)
        eq(row[f'cpu{i}_ratio'],float(ratio))
        ratios.append(ratio)
        counts[f'R{i}']=float(ratio)
        counts[f'I{i}']=a
        counts[f'U{i}']=u
        counts[f'low{i}']=sum((mask>>i)&1 for mask in masks)
    bad=[str(i) for i,x in enumerate(ratios) if 10*x<9]
    tiles=[int(row[f'npu{i}_tiles']) for i in range(2)]
    gaps=[int(row[f'npu{i}_max_gap_ps'])/1000000 if n==100 else float(row[f'max_gap{i}_us']) for i in range(2)]
    lost=[int(row[k+'_loss']) for k in ('isp','display')]
    require(min(tiles)>0 and min(gaps)>0 and max(gaps)<=n*100)
    require(min(lost)>=0)
    main=int(not bad and max(lost)==0)
    target=int(main and low*10<=n)
    # Descriptive sensitivity test. The acceptance rule above never uses an average.
    average=sum(ratios,Fraction(0))/4
    pooled=Fraction(sum(counts[f'I{i}'] for i in range(4)),sum(counts[f'U{i}'] for i in range(4)))
    require(min(ratios)<=average<=max(ratios) and min(ratios)<=pooled<=max(ratios))
    require(main==int(row.get('quality_pass',row.get('joint_pass'))))
    if 'short_target' in row:require(int(row['short_target'])==target)
    slots,grants=int(row['slots']),int(row['grants'])
    require(slots>=grants>0)
    return dict(ms=n//10,slices=n,cycles=n*100000,primary=main,with_short=target,
        mean_R=float(average),pooled_R=float(pooled),
        hidden_by_mean=int(bool(bad) and 10*average>=9),hidden_by_pool=int(bool(bad) and 10*pooled>=9),
        slow_cores='|'.join(bad),min_R=float(min(ratios)),low=low,longest_low=longest,low_core_obs=lowcores,
        **counts,tiles0=tiles[0],tiles1=tiles[1],tiles=sum(tiles),gap0_us=gaps[0],gap1_us=gaps[1],
        isp_loss=lost[0],display_loss=lost[1],isp_due=int(row['isp_due']),display_due=int(row['display_due']),
        slots=slots,grants=grants,idle=slots-grants)

def evaluate():
    cases=load(OUT/'各例原件与分母位置.csv')
    actual=indexed(load(OUT/'启动记录索引.csv'),'pc_relative')
    summaries={};masks={};roi={}
    for stage,rows in group(cases,'stage').items():
        if stage=='43A':continue
        data=indexed(load(stage+'/summary.csv'),'case')
        require(set(data)==set(indexed(rows,'case')))
        if 'low_mask' not in next(iter(data.values())):
            values=indexed(load(stage+'/low_masks.csv'),'case')
        else:values=data
        for z in rows:
            label=stage,z['case']
            row=data[z['case']]
            summaries[label]=row
            if row.get('quality_pass',row.get('joint_pass'))=='':
                require(z['actual_folder']==z['base_folder'],label)
                continue
            require(z['actual_folder']!=z['base_folder'],label)
            masks[label]=tuple(int(c,16) for c in values[z['case']]['low_mask'])
            roi[label]=z
    def raw(stage,c):
        # 4.3B summary omits integer counters. The exact same run was re-read under 4.4A.
        if stage=='43B':
            candidate='44A',c
            require(refs[candidate]['actual_folder']==refs[stage,c]['actual_folder'])
            require(refs[candidate]['stats_sha256']==refs[stage,c]['stats_sha256'])
            stage='44A'
        return summaries[stage,c]
    refs=indexed(cases,'stage','case')
    unique=[]
    for path,rows in group(list(roi.values()),'actual_folder').items():
        owner=actual[path];require(owner['used']=='1')
        main=[r for r in rows if not int(r['reused'])]
        require(len(main)==1,path,main)
        z=main[0];label=z['stage'],z['case'];r=summaries[label]
        require(label==(owner['batch'],owner['case']))
        den=z['base_stage'],z['base_case']
        require(refs[den]['actual_folder']==z['base_folder'])
        primary=metrics(r,raw(*label),raw(*den),masks[label])
        aliases=[]
        for entry in rows:
            pair=entry['stage'],entry['case']
            require(entry['base_folder']==z['base_folder'] and entry['stats_sha256']==z['stats_sha256'],pair,label)
            require(masks[label]==masks[pair] and metrics(summaries[pair],raw(*pair),raw(*den),masks[pair])==primary,pair)
            if pair!=label:aliases.append('/'.join(pair))
        pulse=primary['ms']==10
        v=r.get('input')=='V'
        hz=int(r.get('hz',90 if v else 75))
        require(hz in (75,90) and primary['isp_due']*1000==hz*1080*primary['ms'])
        unique.append(dict(stage=label[0],case=label[1],attempt=z['actual_attempt'],mode=z['mode'],
             seed=r.get('seed','b' if v else 'original'),video_hz=hz,
             phase_us=int(r['phase_us']) if not pulse else (500 if v else 5000),
             phase_layout=r.get('layout','A' if v else 'sync'),
             addr=r['input'] if label[0]=='44B' else r.get('addr','O'),
             pulse_us=r.get('t',''),**primary,base_stage=den[0],base_case=den[1],
             reuse_count=len(aliases),aliases='|'.join(sorted(aliases)),
             stats_sha256=z['stats_sha256'],pc_path=path,base_path=z['base_folder']))
    unique.sort(key=lambda x:(x['stage'],x['case']))
    indexed(unique,'stage','case')
    require(len(unique)+sum(z['reuse_count'] for z in unique)==len(roi))
    counts=[]
    for stage,t in group(unique,'stage').items():
        require(len({x['ms'] for x in t})==1)
        counts.append(dict(stage=stage,ms=t[0]['ms'],new_mixed=len(t),also_used_as=sum(x['reuse_count'] for x in t),
            primary=sum(x['primary'] for x in t),not_primary=sum(1-x['primary'] for x in t),
            hidden_by_mean=sum(x['hidden_by_mean'] for x in t),hidden_by_pool=sum(x['hidden_by_pool'] for x in t),
            both=sum(x['with_short'] for x in t),media_issues=sum(bool(x['isp_loss']+x['display_loss']) for x in t),
            **{f'c{i}_below':sum(str(i) in x['slow_cores'] for x in t) for i in range(4)}))
    emit('混跑逐例总表.csv',unique)
    emit('混跑逐批去重计数.csv',counts)
    errors=[dict(stage=x['stage'],case=x['case'],ms=x['ms'],slow_cores=x['slow_cores'],
              **{k:x[k] for k in ('R0','R1','R2','R3','mean_R','pooled_R','hidden_by_mean','hidden_by_pool',
                                  'low','longest_low','isp_loss','display_loss','base_stage','base_case')})
              for x in unique if x['slow_cores']]
    emit('未过逐核门槛的两种平均值.csv',errors)
    print('Per-core failures',len(errors),'concealed by mean',sum(x['hidden_by_mean'] for x in errors),
          'concealed when pooling',sum(x['hidden_by_pool'] for x in errors))
    print('Checked scored roles',len(roi),'unique measured runs',len(unique),
          'of which primary failures',sum(1-x['primary'] for x in unique),'100-us masks',sum(x['slices'] for x in unique))
    return unique,counts
if __name__=='__main__':evaluate()
