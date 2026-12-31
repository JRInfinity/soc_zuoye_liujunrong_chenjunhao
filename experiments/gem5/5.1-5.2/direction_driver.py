"""No feedback. Actions apply after events at the boundary. Nothing is rescheduled."""
import json
from probe_reference import ProbeDriver, US

class DirectionDriver(ProbeDriver):
    def __init__(self,simulator,simulate_for,system,cpus,npus,streams,budget,args,out):
        args.probe_mode="regression"
        super().__init__(simulator,simulate_for,system,cpus,npus,streams,budget,args,out)
        self.operation=args.direction_mode
        self.period=args.budget_period
        self.window=args.roi_ticks//US
        self.width=args.block_us
        self.edge_log=(out/'edges.jsonl').open('w')
        self.decision=(out/'switch_control.jsonl').open('w')
    def setting(self,t):
        if self.operation=='force':
            return (40 if 5000<=t<10000 else 28, 1 if 15000<=t<20000 else 2 if 20000<=t<25000 else 0)
        if self.operation and t%20<self.width:
            device=(t//20)%2 if self.operation=='alt' else int(self.operation[-1])
            return self.period,1<<device
        return self.period,0
    def capture(self,tick,marker=None,hard=False):
        t,r=divmod(tick-self.start,US)
        assert r==0 and self.m5.curTick()==tick
        gate=list(self.budget.probeGateSnapshot())
        assert not gate[2]
        p,mask=self.setting(t) if t<self.window else (gate[5],gate[1])
        if (p,mask)!=(gate[5],gate[1]):
            if gate[5]!=p: self.budget.setPeriodCycles(p)
            if gate[1]!=mask: self.budget.setProbeGate(mask,False)
            post=list(self.budget.probeGateSnapshot())
            expected=gate.copy()
            expected[1],expected[5]=mask,p
            assert post==expected,(post,expected)
            self.decision.write(json.dumps([t,gate,post],separators=(',',':'))+'\n')
        self.edge_log.write(json.dumps([t,gate,mask,None,None,p],separators=(',',':'))+'\n')
        if hard:
            cpu=[[int(inst.value),int(cycles.value),*c.dcache.readTargetSnapshot()] for c,(inst,cycles) in zip(self.cpus,self.cpu_stats,strict=True)]
            raw=dict(tick=tick,edge="",gate=gate,after=[mask,0],after_period=p,cpu=cpu,
                npu=[n.probeDmaSnapshot() for n in self.npus],stream=[s.snapshot() for s in self.streams],
                memory=self.ctrl.probeMemorySnapshot(),banks=self.ctrl.probeBankSnapshot(),evict=self.ctrl.probeEvictions())
            if hasattr(self.npus[0],"requestStateSnapshot"):
                raw["request_state"]=[n.requestStateSnapshot() for n in self.npus]
            assert gate[0]==raw["memory"][0]==tick
            self.file.write(json.dumps(raw,separators=(',',':'))+'\n')
            self.rows+=1
    def advance(self,ticks,marker):
        begin=self.m5.curTick()
        start=(begin-self.start)//US
        finish=start+ticks//US
        cuts=[finish]
        if self.operation in ('one0','one1','alt'):
            cuts=sorted([v for t in range(start,finish,20) for v in (t+self.width,t+20)])
        for t in cuts:
            end=self.start+t*US
            actual=self.simulate_for(end-self.m5.curTick(),marker)
            assert actual==end
            self.capture(end,hard=t==finish)
        return end
    def close(self):
        self.edge_log.close()
        self.decision.close()
        return super().close()
