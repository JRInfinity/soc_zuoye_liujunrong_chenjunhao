"""Human-sized numerical checks. Read only; use after results.py and phase_audit.py."""
from verify import *
def print_table(rows,names):
    names=names.split()
    print(' '.join(names))
    for r in rows:print(' '.join(str(r[n]) or '-' for n in names))
if __name__=='__main__':
    print_table(read('coverage.csv'),'mode pass20 pass40 pass80 pass_unlimited lows worst_ipc max_streak tiles npu_requests gate_windows highs pulses exposure rejected gate_idle')
    print_table(read('common.csv'),'lhs rhs common new_fails recovered tiles_l tiles_r tiles_diff rel_tiles low_diff')
    print_table(read('pm_match.csv'),'ps n overlap gate_diff auth_diff confounded low_ps low_pm ps_pass pm_pass tiles_ps tiles_pm')
    print_table(read('interaction.csv'),'layout B low_slices tiles npu_requests pulses gate_idle pulse_hamming gate_hamming')
    joint=[r for r in read('decisions.csv') if r['case']=='e75B1024_000-ps40' and int(r['slice']) in (6,7,8)]
    print_table(joint,'case slice P S pulse gate period decision_tick kept_slot second_slot unmodified_second first_block_tick first_block_npu blocked slots grants npu0 npu1 tiles0 tiles1 low')
    for role in ('ps40','ps39','s40','s39','pm40','pm39'):
        q=[r for r in read('pulse_alignment.csv') if r['mode']==role]
        print(role,'near 10-window spacing',sum(int(r['spacing10']) for r in q),'of',sum(int(r['pulses'])-1 for r in q),'last block',sum(int(r['tail_pulses']) for r in q),'in phase change',sum(int(r['action_transition']) for r in q))
    print('total passed',sum(int(r['pass40']) for r in read('summary.csv') if r['kind']=='main' and r['pass40']!=''))
    print('S and P missing samples (nonU)',sum(int(r['s_missing']) for r in read('summary.csv') if r['pass40']!=''),sum(int(r['p_missing']) for r in read('summary.csv') if r['pass40']!=''))
    print('max marker delay ps',max(int(r['max_error_ps']) for r in read('summary.csv')))
