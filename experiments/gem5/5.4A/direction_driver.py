"""Only post-event gate changes. Observe the first actual blocked slot in each enabled 100 us window."""
import json
from probe_reference import ProbeDriver, US
from bank_control import Observer,mask_at,ACTIVE
class DirectionDriver(ProbeDriver):
    def __init__(self,simulator,simulate_for,system,cpus,npus,streams,budget,args,out):
        args.probe_mode='regression'
        super().__init__(simulator,simulate_for,system,cpus,npus,streams,budget,args,out)
        self.operation=args.direction_mode
        self.controller=Observer(self.operation)
        self.period=args.budget_period
        self.window=args.roi_ticks//US
        self.width=args.block_us
        assert self.width==4 and not args.feedback_baseline and not args.budget_track
        self.edge_log=(out/'edges.jsonl').open('w')
        self.decision=(out/'switch_control.jsonl').open('w')
        self.signals=(out/'bank_decisions.jsonl').open('w')
        self.trace=(out/'first_block.jsonl').open('w')
        self.first=False
        self.last_gate=None
    def capture(self,tick,marker=None,hard=False):
        t,r=divmod(tick-self.start,US)
        assert r==0 and self.m5.curTick()==tick
        gate=list(self.budget.probeGateSnapshot())
        assert not gate[2] and gate[5]==self.period
        if hard:
            bank=self.ctrl.probeBankSnapshot()
            result=self.controller.sample(t,bank,self.sources,t<self.window)
            if result is not None:
                self.signals.write(json.dumps(result,separators=(',',':'))+'\n')
            self.first=False
        mask=mask_at(self.controller.action,t) if t<self.window else gate[1]
        post=gate
        if mask!=gate[1]:
            self.budget.setProbeGate(mask,False)
            post=list(self.budget.probeGateSnapshot())
            check=gate.copy();check[1]=mask
            assert post==check
            self.decision.write(json.dumps([t,gate,post],separators=(',',':'))+'\n')
        self.last_gate=post
        self.edge_log.write(json.dumps([t,gate,mask,None,None,self.period],separators=(',',':'))+'\n')
        if hard:
            cpu=[[int(inst.value),int(cycles.value),*c.dcache.readTargetSnapshot()] for c,(inst,cycles) in zip(self.cpus,self.cpu_stats,strict=True)]
            raw=dict(tick=tick,edge="",gate=gate,after=[mask,0],after_period=self.period,cpu=cpu,
                npu=[n.probeDmaSnapshot() for n in self.npus],stream=[s.snapshot() for s in self.streams],
                memory=self.ctrl.probeMemorySnapshot(),banks=bank,evict=self.ctrl.probeEvictions(),
                request_state=[n.requestStateSnapshot() for n in self.npus])
            assert gate[0]==raw['memory'][0]==tick
            self.file.write(json.dumps(raw,separators=(',',':'))+'\n')
            self.rows+=1
    def advance(self,ticks,marker):
        begin=self.m5.curTick()
        start=(begin-self.start)//US
        finish=start+ticks//US
        cuts=[finish] if not self.operation else [x for t in range(start,finish,20) for x in (t+4,t+20)]
        for t in cuts:
            end=self.start+t*US
            prev=self.last_gate
            if prev[1] and not self.first:
                # Always wait for the real event. No cancellations, no synthetic grant.
                while prev[4]<=end:
                    slot=prev[4];assert slot>self.m5.curTick()
                    assert self.simulate_for(slot-self.m5.curTick(),marker)==slot
                    after=list(self.budget.probeGateSnapshot())
                    assert after[0]==slot and after[6]==prev[6]+1
                    if after[9]>prev[9]:
                        self.first=True
                        self.trace.write(json.dumps([start,prev,after],separators=(',',':'))+'\n')
                        break
                    prev=after
            if end>self.m5.curTick():assert self.simulate_for(end-self.m5.curTick(),marker)==end
            self.capture(end,hard=t==finish)
        return end
    def close(self):
        for f in (self.edge_log,self.decision,self.signals,self.trace):f.close()
        return super().close()
