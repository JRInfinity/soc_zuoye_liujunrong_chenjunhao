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
        self.k,self.step_delta=args.pulse_k,args.pulse_step
        self.events=(out/'openings.jsonl').open('w')
        self.bins=(out/'bins.jsonl').open('w')
    def setting(self,t):
        return self.period+(self.step_delta if t==self.k*100 else 0),0
    def capture(self,tick,marker=None,hard=False):
        t,r=divmod(tick-self.start,US)
        assert r==0 and self.m5.curTick()==tick
        gate=list(self.budget.probeGateSnapshot())
        assert not gate[2]
        p,mask=self.setting(t) if t<self.window else (gate[5],gate[1])
        assert not mask and not gate[1]
        if gate[5]!=p:
            self.budget.setPeriodCycles(p)
            post=list(self.budget.probeGateSnapshot())
            expected=gate.copy()
            expected[5]=p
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
        index=(begin-self.start)//(100*US)
        end=begin+ticks
        assert ticks==100*US
        gate=list(self.budget.probeGateSnapshot())
        snap=[]
        if gate[4]:
            # Log first real slot events after each boundary. Continue to first grant if idle.
            for pos in range(64):
                last=gate
                at=gate[4]
                assert at>self.m5.curTick() and at<begin+5*US
                reached=self.simulate_for(at-self.m5.curTick(),marker)
                assert reached==at
                gate=list(self.budget.probeGateSnapshot())
                assert gate[6]==last[6]+1 and gate[4]==at+gate[5]*1000
                snap.append([at,gate[4],gate[5],gate[6],gate[7],*gate[18:22]])
                if pos>=3 and gate[7]>last[7]:break
        self.events.write(json.dumps([index+1,snap],separators=(',',':'))+'\n')
        if gate[4] and (not self.k or self.k<=index<self.k+5):
            # Cumulative completions on a 500 ns grid. Merge with slot samples if needed.
            marks=[]
            assert self.m5.curTick()<begin+US//2
            for j in range(1,201):
                at=begin+j*(US//2)
                reached=self.simulate_for(at-self.m5.curTick(),marker)
                assert reached==at
                marks.append([n.probeDmaSnapshot()[2] for n in self.npus])
            self.bins.write(json.dumps([index+1,marks],separators=(',',':'))+'\n')
        else:
            reached=self.simulate_for(end-self.m5.curTick(),marker)
            assert reached==end
        self.capture(end,hard=True)
        return end
    def close(self):
        self.events.close()
        self.bins.close()
        self.edge_log.close()
        self.decision.close()
        return super().close()
