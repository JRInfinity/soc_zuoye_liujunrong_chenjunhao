"""Post-simulation only. Decision k taken after window k, act in k+1."""
from contrastE import *
from offlineE import keyed
S=keyed(T/'summary.csv')
def proof(c):
    return Path('baseline/proof')/c if S[c]['origin']!='E' else Path(S[c]['run'])
def checksums(c):
    return {r['raw_file']:r['raw_sha256'] for r in json.loads((proof(c)/'receipt.json').read_text())['raw']}
W={k[:-7]:w for k,w in groups() if k.endswith('-Zero20')}
assert len(W)==32
R=[];runs=[];dec=[];ex=[];units=[];imp=[]
for name,w in groupby(rows(T/'windows.csv.gz'),lambda t:t['case']):
    w=list(w);u=S[name]['input'];ref=u+'-Zero20';orig=W[u];m=S[name]
    active=both=dense=multi=count0=miss=0
    assert len(w)==len(orig)==400
    dif=[int(q['slice']) for o,q in zip(orig,w) if q['width']!=o['width']]
    logs=list(map(json.loads,(proof(name)/'bank_decisions.jsonl').read_text().splitlines()))
    assert len(logs)==395
    for k in range(5,400):
        d=logs[k-5];x=w[k-1];y=w[k];j=k+1
        assert int(y['slice'])==d['j']==j
        matched=int(y['matched']);busy=int(y['dense']);quiet=int(y['quiet'])
        live=0;args={}
        for i in range(4):
            r=int(x[f'reads{i}']);h=int(x[f'targets{i}']);n=int(x[f'cpu{i}_inst'])
            if matched>>i&1 and n and r+h and not (r>=1024 or (r>=256 and h>=1536)):live|=1<<i
            assert d['recent'][i]==[r,h,n]
            args.update({f'i{i}':n,f'r{i}':r,f'h{i}':h,f'R{i}0':x[f'R{i}0'],f'R{i}1':x[f'R{i}1']})
        assert d['active_mask']==live and d['matched']==matched and d['dense']==busy and d['quiet']==quiet
        branch='keep' if x['P']==NA else 'no_match' if not matched else 'dense' if busy else 'zero' if quiet==matched else 'multi' if live.bit_count()>=2 else 'ordinary'
        assert int(y['width'])=={'keep':int(x['width']),'no_match':0,'dense':20,'zero':0,'multi':12,'ordinary':4}[branch]
        active+=live.bit_count()>=2;both+=matched.bit_count()>=2;dense+=bool(busy);multi+=branch=='multi';count0+=matched==0;miss+=branch=='keep'
        dec.append(dict(case=name,k=k,j=j,decision_tick=x['end_tick'],P=x['P'],matched=matched,quiet=quiet,dense=busy,active=live,branch=branch,**args,
            **{z:y[z] for z in ['width','first_block_tick','first_block_npu','blocked','npu0','npu1','tiles0','tiles1','mask']},
            **{'zero20_'+z:orig[k][z] for z in ['width','blocked','npu0','npu1','tiles0','tiles1','mask']}))
    for width,span in groupby(enumerate(w,1),lambda y:y[1]['width']):
        span=list(span);a,b=span[0][0],span[-1][0];sl=w[a-1:b]
        runs.append(dict(case=name,start_slice=a,end_slice=b,width=width,windows=b-a+1,first_observed=next((z['first_block_tick'] for z in sl if z['first_block_tick']),NA),
             blocked=sumi(sl,'blocked'),grants0=sumi(sl,'npu0'),grants1=sumi(sl,'npu1'),tiles0=sumi(sl,'tiles0'),tiles1=sumi(sl,'tiles1'),low=sum(z['mask']!='0' for z in sl)))
    first=dif[0] if dif else None
    oo=checksums(ref);nn=checksums(name)
    for f in ('mapping.json','probe.jsonl','cpu0_service.bin','switches.tsv','edges.jsonl','first_block.jsonl','activity_edges.jsonl','cpu0_phase.tsv','switch_control.jsonl','release_witness.jsonl'):
        if f not in nn and f not in oo:continue
        assert f in oo and f in nn
        eq=nn[f]==oo[f]
        if not dif:assert eq,(ref,name,f)
        ex.append(dict(case=name,ref=ref,file=f,same_schedule=int(not dif),identical=int(eq),orig=oo[f],current=nn[f]))
    bothpass=m['pass40']==S[ref]['pass40']=='1'
    a0=orig[first-1] if first else None;b0=w[first-1] if first else None
    R.append(dict(input=u,group=m['group'],matched2=both,active2=active,dense=dense,branch12=multi,no_match=count0,no_sample=miss,
      first_diff=first or NA,changed=len(dif),first_width=b0['width'] if first else NA,first_width_old=a0['width'] if first else NA,
      first_block=b0['first_block_tick'] if first else NA,first_blocked_delta=int(b0['blocked'])-int(a0['blocked']) if first else NA,
      different_grant_windows=sum((a['npu0'],a['npu1'])!=(b['npu0'],b['npu1']) for a,b in zip(orig,w)),
      rescued_windows=sum(a['mask']!='0' and b['mask']=='0' for a,b in zip(orig,w)),
      new_low_windows=sum(a['mask']=='0' and b['mask']!='0' for a,b in zip(orig,w)),
      dgrant=amount(m)-amount(S[ref]),dblocked=int(m['gate_idle'])-int(S[ref]['gate_idle']),dtiles_common=int(m['tiles'])-int(S[ref]['tiles']) if bothpass else NA))
    for role in ('Zero20','P12','Zero12','P40','Boost','Joint','F40'):
        prev=S[u+'-'+role];ok=m['pass40']==prev['pass40']=='1'
        for cpu in (0,2):
            key='useful'+('' if cpu==0 else '2');measure='unit'+('' if cpu==0 else '2')
            assert m[measure]==prev[measure]
            units.append(dict(input=u,group=m['group'],ref=role,cpu=cpu,unit=m[measure],common_pass=int(ok),ref_work=prev[key],work=m[key],
                  dwork=int(m[key])-int(prev[key]) if ok and NA not in (prev[key],m[key]) else NA,
                  u_work=S[u+'-U'][key],ref_low=prev[f'low{cpu}'],low=m[f'low{cpu}'],ref_ratio=prev[f'cpu{cpu}_ratio'],ratio=m[f'cpu{cpu}_ratio']))
    for a,b in zip(orig,w):
        if m['group']=='dual':
            imp.append(dict(input=u,slice=b['slice'],**{pre+z:v[z] for pre,v in (('old_',a),('new_',b)) for z in
                ('mask','width','blocked','npu0','npu1','tiles0','tiles1','cpu0_inst','cpu2_inst','reads0','reads2','targets0','targets2')}))
assert len(dec)==12640 and len(imp)==3200 and len(R)==32
for name,rr in [('decisions',dec),('per_input',R),('width_spans',runs),('dual_comparison',imp),('matched_work',units),('same_probe',ex)]:write(name,rr)
print('PASS',len(dec),'decisions',sum(not r['changed'] for r in R),'identical trajectories to Zero20')
