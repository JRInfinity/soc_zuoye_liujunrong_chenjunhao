"""Secondary diagnostic, no simulator import, no changes to protocol or cutoffs."""
from verify import *
def save(name,t):
    with (R/name).open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,t[0].keys(),lineterminator='\n');w.writeheader();w.writerows(t)
def main():
    summary=read('summary.csv'); assert len(summary)==60
    groups=defaultdict(list)
    for x in summary:
        if x['mode']!='cpu-only':groups[x['mode']].append(x)
    output=[]
    for name,v in groups.items():
        assert len(v)==5
        sums=lambda k:sum(int(x[k]) for x in v)
        assert sums('low_slices')<=sums('low_core_slices')
        share=[F(int(x['npu0_tiles']),int(x['tiles'])) for x in v]
        output.append(dict(method=name,low=sums('low_slices'),cpu0_low=sums('low0'),cpu1_low=sums('low1'),cpu2_low=sums('low2'),cpu3_low=sums('low3'),
            tiles0=sums('npu0_tiles'),tiles1=sums('npu1_tiles'),share0_min=float(min(share)),share0_max=float(max(share)),
            worst_gap0=max(float(x['max_gap0_us']) for x in v),worst_gap1=max(float(x['max_gap1_us']) for x in v),
            gates=sums('gate_windows'),changes=sums('changes'),off=sums('gate_closings'),pulses=sums('pulses'),recover=sums('recoveries'),
            reject_block=sums('block_reject'),reject_space=sums('spacing_reject'),reject_cap=sums('budget_reject'),
            rejected=sums('rejected'),total_slow_and_gate=sums('exposure'),gate_idle=sums('gate_idle')))
    save('limits.csv',output)
    p=read('pm_match.csv');assert len(p)==10
    for role in ('ps40','ps39'):
        rows=[r for r in p if r['ps'].endswith(role)]
        x=[int(r['low_ps'])-int(r['low_pm']) for r in rows]
        print(role,'low difference vs PM',x,'sum',sum(x),'max abs fraction NPU grants',float(max(F(abs(int(r['auth_diff'])),int(r['auth_pm'])) for r in rows)))
    print('Control equality checks',len(read('equivalent.csv')))
if __name__=='__main__':main()
