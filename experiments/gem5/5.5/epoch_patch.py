from pathlib import Path
def edit(name,changes):
    p=Path(name);t=p.read_text()
    for src,dst in changes:
        assert src in t,(name,src)
        t=t.replace(src,dst)
    p.write_text(t)
edit('plan.py',[('25_000*US','30_000*US'),("('smoke','reference')]", "('smoke','reference30')]+[Case(a,'p40',kind='smoke',window_us=6000) for a in ('C-H0','C-H1')]"),("c.kind=='reference'", "c.kind=='reference30'"),("ROOT/'pointer-dual'", "ROOT/'dual-main'"),("('--gem5-source',ROOT/'gem5')", "('--gem5-source',ROOT/'gem5'),('--binary-second',ROOT/'phase-main'),('--dynamic-epoch-ns',30000000)")])
edit('system_direction.py',[('25000000','30000000'),('        markers.append(m5.curTick())','        if event.getCode()!=0:raise ValueError(f"Early phase marker {event.getCode()} after {markers}")\n        markers.append(m5.curTick())')])
edit('service.py',[("c.kind=='reference'", "c.kind=='reference30'")])
edit('campaign.py',[("run_group('smoke',probes(),2)","run_group('smoke',probes(),jobs)")])
edit('ledger.py',[("if c.kind!='main':continue","if c.kind!='main':continue")])
