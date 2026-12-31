from verify import *
import statistics as st
def stat(x,key):
    values=[float(r[key]) for r in x]
    return (sum(values),min(values),max(values))
def report():
    src=read('pairs_all.csv')
    cases=read('summary.csv')
    follow=read('followup.csv')
    s=read('effects.csv')
    print('Main non-U joint',Counter((x['input'],x['pass40']) for x in cases if x['pass40']))
    print('Hold -> pulse',Counter((x['passes_hold'],x['passes_pulse']) for x in follow))
    print('Gate phases',Counter(r['end_phase_ps'] for r in read('actions.csv')))
    print('Passed cpu',Counter(r['cpu_pass'] for r in cases if r['pass40']))
    print('Passed video',Counter(r['media_pass'] for r in cases if r['pass40']))
    print('Full minus 5-window net',stat(follow,'d_low_tail'),sum(int(x['d_low_tail'])!=0 for x in follow))
    for mode in ['fast','slow']:
        for quality in ('strict','exploratory'):
            for span in ('1','3','5','2-5'):
                a=[r for r in src if r['action']==mode and (r['quality']=='0')==(quality=='strict') and r['span']==span]
                if not a:continue
                print(mode,quality,span,len(a),Counter(r['low_outcome'] for r in a),
                      'low',sum(int(r['signal_low']) for r in a),sum(int(r['neutral_low']) for r in a),
                      'tiles',sum(int(r['signal_tiles']) for r in a),sum(int(r['neutral_tiles']) for r in a),
                      'req',sum(int(r['signal_npu_grants']) for r in a),sum(int(r['neutral_npu_grants']) for r in a),
                      'worst_pp',round(st.mean(float(r['diff_worst_pp']) for r in a),5))
                if span=='5':
                    print('counts improved/equal/worse by worst core:',Counter((float(r['diff_worst_pp'])>0)-(float(r['diff_worst_pp'])<0) for r in a))
                    for arm in ['signal','control']:
                        subset=[row for row in s if row['span']==span and row['case'] in [r[arm] for r in a]]
                        print(arm,'add/clear',sum(int(r['added']) for r in subset),sum(int(r['removed']) for r in subset),'tile and grant ranges',stat(subset,'d_tiles'),stat(subset,'d_npu_grants'))
    for r in read('contrast.csv'):
        if r['input']=='all':continue
        print(*(r[f] for f in 'input action quality pairs better tie worse signal_low neutral_low signal_tiles neutral_tiles signal_npu_grants neutral_npu_grants'.split()),round(float(r['diff_worst_pp']),5))
if __name__=='__main__':report()
