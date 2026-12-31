"""Read-only, offline cross-check of dual exposures, window signatures and controller receipts."""
from offlineE import *
import xml.etree.ElementTree as Tree
def validate_actions(S):
    for path in ('tables/derived.sha256','regress.pass'):hashed(path)
    for p in ['low_windows','paired_tiles','paired_gap','first_decision']:
        assert Tree.parse('statsE/plots/'+p+'.svg').getroot().tag.endswith('svg')
    cases=keyed('cases.csv')
    compare={x['input']:x for x in read('tables/per_input.csv')}
    ids=[x['input'] for x in cases.values() if x['group']=='dual']
    assert len(ids)==8 and len(compare)==len(cases)==32
    totals=0
    for c,g in groupby(read('tables/decisions.csv'),lambda t:t['case']):
        n=0
        for k,v in enumerate(g,5):
            assert (int(v['k']),int(v['j']),int(v['decision_tick']))==(k,k+1,30000000000+100000000*k)
            def match(i):
                a=v[f'R{i}0'];b=v[f'R{i}1']
                return a not in ('','NA') and b not in ('','NA') and 20*max(Q(a),Q(b))>17
            mask=sum(1<<i for i in range(4) if match(i))
            a=d=q=0
            for i in range(4):
                if not (mask>>i)&1:continue
                r,h,inst=(int(v[b+str(i)]) for b in ['r','h','i'])
                assert min(r,h,inst)>=0
                if inst:
                    if r>=1024 or r>=256 and h>=1536:d+=1<<i
                    elif r+h:a+=1<<i
                    else:q+=1<<i
            assert [mask,a,d,q]==[int(v[z]) for z in ('matched','active','dense','quiet')],(c,k)
            if v['P']!='NA':assert int(v['width'])==(20 if d else 12 if a.bit_count()>1 else 4 if mask!=q else 0)
            if v['branch']=='multi':n+=1
        assert k==399 and n==int(compare[cases[c]['input']]['branch12']);totals+=1
    assert totals==32
    expected={x['input']:x for x in read('tables/edge_effect.csv')};seen=set()
    for u,g in groupby(read('tables/edge_comparison.csv.gz'),lambda q:q['input']):
        assert u not in seen and u in ids
        seen.add(u)
        ledgers=defaultdict(Counter);diffs=services=0
        for j,row in enumerate(g):
            i=j//25
            assert int(row['slice'])==i+1
            for prefix,mode in [('old_','Zero20'),('new_','Multi12')]:
                t,mask,slot,blocked,nat,x,y,video=[int(row[prefix+k]) for k in ('t','mask','slot','blocked','natural','n0','n1','video')]
                assert slot==30000000000+40000+t*1000000 and t==4*j
                assert mask in [0,1<<(j//5%2)] and (mask or not blocked)
                assert x+y+video+nat+blocked==100 and (mask!=1 or not x) and (mask!=2 or not y)
                ledgers[mode].update(dict(npu0_requests=x,npu1_requests=y,gate_idle=blocked,mask0_us=4*(mask==1),mask1_us=4*(mask==2),natural_idle=nat))
            diffs+=row['old_mask']!=row['new_mask']
            services+=any(row['old_'+k]!=row['new_'+k] for k in ['blocked','natural','n0','n1','video'])
        assert j==9999 and diffs==int(expected[u]['mask_diff_4us']) and services==int(expected[u]['service_diff_4us'])
        for mode,ledger in ledgers.items():
            for field,total in ledger.items():assert int(S[u+'-'+mode][field])==total
    assert seen==set(ids)
    same=keyed('reviewE/formal-crosscheck-01/zero20_prefix.csv')
    for k,v in same.items():
        p=compare[cases[k]['input']]
        assert int(v['mismatches'])==0 and int(v['same_executed_widths'])==int(not int(p['changed']))
    for r in read('tables/same_probe.csv'):
        if r['same_schedule']=='1':assert r['orig']==r['current'] and r['identical']=='1'
    print('PASS independent portable mask, 12us/20us branches, 8 paired 4us traces, prefix and plots',flush=True)
