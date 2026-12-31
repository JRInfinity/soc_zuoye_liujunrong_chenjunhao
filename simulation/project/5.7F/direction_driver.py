"""Post-event samples; capture actual opening slots, gate intervention, return to base."""
import json
from probe_reference import ProbeDriver,US
from bank_control import Observer,mask_at
def emit(f,x):f.write(json.dumps(x,separators=(',',':'))+'\n')
class DirectionDriver(ProbeDriver):
    def __init__(self,simulator,simulate_for,system,cpus,npus,streams,budget,args,out):
        args.probe_mode='regression'
        super().__init__(simulator,simulate_for,system,cpus,npus,streams,budget,args,out)
        self.operation=args.direction_mode
        self.controller=Observer(self.operation,args.budget_period,args.pm_windows)
        self.window=args.roi_ticks//US
        assert args.block_us==4 and not args.feedback_baseline and not args.budget_track
        self.files=[(out/(n+'.jsonl')).open('w') for n in ('edges','switch_control','bank_decisions','first_block','openings','first_release')]
        self.edge_log,self.decision,self.signals,self.trace,self.openings,self.release=self.files
        self.pending_release=None
        assert self.sources[6]=="cpu0.data"
    def capture(self,tick,marker=None,hard=False):
        t,r=divmod(tick-self.start,US)
        assert r==0 and self.m5.curTick()==tick
        gate=list(self.budget.probeGateSnapshot())
        assert not gate[2] and gate[5]==self.controller.period
        if hard:
            bank=self.ctrl.probeBankSnapshot()
            cpu=[[int(inst.value),int(cycles.value),*c.dcache.readTargetSnapshot()] for c,(inst,cycles) in zip(self.cpus,self.cpu_stats,strict=True)]
            result=self.controller.sample(t,bank,self.sources,cpu,t<self.window)
            if result is not None:
                emit(self.signals,result)
                if result['prev_gate'] and not result['on']:self.pending_release=t
                if result['on']:self.pending_release=None
            self.first=False
        mask=mask_at(self.controller.on,t) if t<self.window else gate[1]
        p=self.controller.period
        post=gate
        if (mask,p)!=(gate[1],gate[5]):
            if gate[5]!=p:self.budget.setPeriodCycles(p)
            if gate[1]!=mask:self.budget.setProbeGate(mask,False)
            post=list(self.budget.probeGateSnapshot())
            check=gate.copy();check[1]=mask;check[5]=p
            assert post==check
            emit(self.decision,[t,gate,post])
        self.last_gate=post
        emit(self.edge_log,[t,gate,mask,None,None,p])
        if hard:
            raw=dict(tick=tick,edge="",gate=gate,after=[mask,0],after_period=p,cpu=cpu,
                npu=[n.probeDmaSnapshot() for n in self.npus],stream=[s.snapshot() for s in self.streams],
                memory=self.ctrl.probeMemorySnapshot(),banks=bank,evict=self.ctrl.probeEvictions(),
                request_state=[n.requestStateSnapshot() for n in self.npus])
            assert gate[0]==raw['memory'][0]==tick
            emit(self.file,raw);self.rows+=1
    def advance(self,ticks,marker):
        start=(self.m5.curTick()-self.start)//US
        assert ticks==100*US
        finish=start+100
        cuts=[finish] if not self.operation else [x for t in range(start,finish,20) for x in (t+4,t+20)]
        snap=[]
        for t in cuts:
            end=self.start+t*US
            prev=self.last_gate
            observe_off=self.pending_release is not None and t%20==4
            while prev[4] and prev[4]<=end and (len(snap)<4 or (prev[1] and not self.first) or observe_off):
                slot=prev[4];assert slot>self.m5.curTick()
                assert self.simulate_for(slot-self.m5.curTick(),marker)==slot
                after=list(self.budget.probeGateSnapshot())
                assert after[0]==slot and after[6]==prev[6]+1 and after[4]==slot+prev[5]*1000
                if len(snap)<4:snap.append(after)
                if after[9]>prev[9] and not self.first:
                    self.first=True
                    emit(self.trace,[start,prev,after])
                if observe_off:
                    who=(t//20)%2
                    if after[18+who]>prev[18+who]:
                        emit(self.release,[self.pending_release,prev,after])
                        observe_off=False;self.pending_release=None
                prev=after
            if end>self.m5.curTick():assert self.simulate_for(end-self.m5.curTick(),marker)==end
            self.capture(end,hard=t==finish)
        emit(self.openings,[start//100+1,snap])
        return end
    def close(self):
        for f in self.files:f.close()
        return super().close()
