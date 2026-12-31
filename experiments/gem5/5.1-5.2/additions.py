"""Limited diagnostic extensions from the predeclared threshold, independent of observed throughput."""
from plan import *
from native_support import csv_rows,table
from archive_io import write_json,now
from dataclasses import replace
import sys,collections
assert __name__=='__main__'
wave=sys.argv[1]
assert wave in ('boundary','video')
tag=BATCH/('extra-'+wave+'.csv')
assert not tag.exists()
scores={s['case']:s for s in csv_rows(BATCH/'summary.csv')}
tested={c.name:c for c in all_cases() if c.kind in ('main','extra')}
assert set(tested)<=set(scores)
extras=supplements()
oldlen=len(extras)
assert (wave=='boundary')== (not extras)
groups=collections.defaultdict(list)
for c in tested.values():
    if c.hz==75:groups[c.input].append(c)
def passed(c):return scores[c.name]['pass40']=='1'
tmp=[]
def add(c,why):
    if c.name in tested or any(v.name==c.name for v in extras):return
    assert c.kind=='extra'
    extras.append(c)
    tmp.append(dict(case=c.name,why=why,source=c.input.replace('90','75'),requested_at=now()))
for key,cs in groups.items():
    fixed=sorted((c for c in cs if c.mode.startswith('fixed')),key=lambda x:x.period)
    def fx(period):return replace(fixed[0],kind='extra',mode='fixed'+str(period))
    if wave=='boundary':
        # Every 2-cycle transition, one midpoint on each coarser observed pass/fail change.
        for a,b in zip(fixed,fixed[1:]):
            if b.period-a.period>1 and passed(a)!=passed(b):
                add(fx((a.period+b.period)//2),f'pass40_transition_{a.period}_{b.period}')
        if cs[0].addr in ('HDn','HDs') and not passed(fixed[-1]):
            assert fixed[-1].period==44
            if scores[fixed[-1].name]['media_pass']=='1':
                for p in [46,48]:add(fx(p),'44_failed_media_intact')
            else:
                for m in ('one0','one1','alt'):add(replace(fixed[0],kind='extra',mode=m,block=8),'media_loss_at_44')
    else:
        # O synchronous 500 had a 4-cycle gap. After measuring 26, bracket
        # the remaining two-cycle transition as for every other input.
        # The 90 Hz candidate below is still selected only from prior results.
        if key=='e75OS500':
            for a,b in zip(fixed,fixed[1:]):
                if b.period-a.period==2 and passed(a)!=passed(b):
                    add(fx(a.period+1),f'last_integer_{a.period}_{b.period}')
        viable=[c for c in fixed if passed(c)]
        if not viable:viable=[c for c in cs if c.mode in ONLINE and passed(c)]
        if not viable:continue
        winner=viable[0]
        add(replace(winner,kind='extra',mode='cpu-only',hz=90,block=4),'paired_denominator')
        add(replace(winner,kind='extra',hz=90),'lowest_tested_passing_period_or_first_passing_gate')
if wave=='boundary':assert len(extras)<=18
assert len(extras)<=30
if tmp:table(tag,tmp)
else:tag.write_text('case,why,source,requested_at\n')
write_json(BATCH/('supplement-'+wave+'.json'),[asdict(x) for x in extras])
write_json(BATCH/'supplement.json',[asdict(x) for x in extras])
print('appended',len(extras)-oldlen,'total',len(extras))
for x in tmp: print(x['case'],x['why'])
