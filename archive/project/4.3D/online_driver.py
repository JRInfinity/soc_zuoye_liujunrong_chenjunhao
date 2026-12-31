"""4.3C runtime. State comes from the running model at post-event boundaries."""
from fractions import Fraction
import json
from probe_reference import ProbeDriver, US

G,W=10,50
PHASE_CHECK=100
COOLDOWN=1000
HIGH=1.12
SAMPLED_TARGETS=32
HYBRID_TARGETS=320
PERIODS=(500,1000,2000)


class OnlineDriver(ProbeDriver):
    def __init__(self, simulator, simulate_for, system, cpus, npus, streams, budget, args, out):
        args.probe_mode="regression"
        super().__init__(simulator,simulate_for,system,cpus,npus,streams,budget,args,out)
        self.operation=args.online_mode
        if self.operation in ('h96', 'h1024', 'he', 'hl'):
            self.operation='hybrid'
        elif self.operation in ('u20', 'u100'):
            self.operation='demand'
        elif self.operation and self.operation.startswith('r'):
            self.operation='rh'
        else:
            assert self.operation is None
        self.fixed_width=args.probe_width_us
        self.stop_targets=args.probe_stop_targets
        assert self.stop_targets > 0
        self.window=args.roi_ticks//US
        self.clock={}
        self.next_actions=set()
        self.until=0
        self.active=None
        self.events=[]
        self.replay={}
        self.means=None
        if args.online_calibration:
            means=json.loads(args.online_calibration.read_text())
            self.means=tuple(r["wait_ps"]/r["misses"] for r in means)
            assert len(self.means)==4 and all(x>0 for x in self.means)
        if args.online_replay:
            schedule=json.loads(args.online_replay.read_text())
            self.replay=dict(schedule)
            assert len(self.replay)==len(schedule)
            for t,w in schedule:
                assert t%100==0 and w in (20,50,100) and t+G+w<=self.window
        self.bounds=set()
        if self.operation and self.operation!="alert":
            starts=range(100,self.window,100)
            if self.operation[0] in ("p","q"):
                starts=range(100,self.window,int(self.operation[1:]))
            if self.operation in ("rd","rh"):
                starts=self.replay
            widths=(20,50,100) if self.operation in ("hybrid","rh") else (self.fixed_width,)
            for t in starts:
                self.bounds.update(t-width for width in widths)
        self.out=out

    def sample(self,t,hard):
        absolute=self.start+t*US
        gates=self.budget.probeGateSnapshot()
        data={
            "tick":absolute,"edge":"","gate":gates,"after":gates[1:3],"after_period":gates[5],
            "cpu":[[int(inst.value),int(cycles.value),*cpu.dcache.readTargetSnapshot()]
                   for cpu,(inst,cycles) in zip(self.cpus,self.cpu_stats)],
            "npu":[npu.probeDmaSnapshot() for npu in self.npus],
            "stream":[stream.snapshot() for stream in self.streams],
            "memory":self.ctrl.probeMemorySnapshot(),
        }
        assert absolute==gates[0]==data["memory"][0]==self.m5.curTick()
        if hard:
            data["banks"]=self.ctrl.probeBankSnapshot()
            data["evict"]=self.ctrl.probeEvictions()
        return data

    def set_control(self,t,mask,period,data):
        if t==self.window:
            return
        before=self.budget.probeGateSnapshot()
        if before[1]!=mask:
            self.budget.setProbeGate(mask,False)
        if before[5]!=period:
            self.budget.setPeriodCycles(period)
        after=self.budget.probeGateSnapshot()
        assert after[1:3]==[mask,0] and after[5]==period
        assert before[:1]==after[:1] and before[3:5]==after[3:5] and before[6:]==after[6:]
        data["after"]=after[1:3]
        data["after_period"]=after[5]

    def trigger(self,t,raw):
        deltas=[[x-y for x,y in zip(a,b,strict=True)] for a,b in zip(raw,self.clock[t-100],strict=True)]
        ratios=[v[7]/v[6]/base if v[6] else None for v,base in zip(deltas,self.means,strict=True)]
        highest=max((v for v in ratios if v is not None),default=None)
        eligible=[i for i,v in enumerate(ratios) if v is not None and deltas[i][2]>=SAMPLED_TARGETS]
        selected=max(eligible,key=lambda i:(ratios[i],-i),default=-1)
        return highest is not None and highest>HIGH,selected,ratios

    def residual(self,data):
        checks=[]
        for i,it in enumerate(data["npu"]):
            n=self.sources.index(f"npu{i}")
            mem=data["memory"]
            parts=[mem[4+(n*2+d)*9:4+(n*2+d+1)*9] for d in (0,1)]
            checks.append([it[0],it[1],*(p[0] for p in parts),*(max(0,p[2]-data["tick"]) for p in parts)])
        return checks

    def start_pulse(self,t,data,cpu=-1,width=W):
        assert self.active is None
        self.active=dict(t=t,w=width,target_cpu=cpu,counts={}, residual=None)
        self.next_actions.add(t+G)
        self.next_actions.add(t+G+(20 if self.operation=="hybrid" else width))
        self.set_control(t,3,24,data)
        data["edge"]="pause"

    def close_pulse(self,t,data):
        pulse=self.active
        start,w=pulse["t"],t-pulse["t"]-G
        a,b,c,d=(self.clock[k] for k in (start-w,start,start+G,t))
        metrics=[]
        valid=pass5=0
        ranking=[]
        for i,(a0,a1,b0,b1) in enumerate(zip(a,b,c,d,strict=True)):
            pre_i,post_i=a1[0]-a0[0],b1[0]-b0[0]
            pre_c,post_c=a1[1]-a0[1],b1[1]-b0[1]
            pre_n,post_n=a1[2]-a0[2],b1[2]-b0[2]
            metrics.append((pre_i,post_i,pre_c,post_c,pre_n,post_n))
            if min(pre_i,post_i,pre_c,post_c)>0 and min(pre_n,post_n)>=SAMPLED_TARGETS:
                valid|=1<<i
                left,right=pre_i*post_c,post_i*pre_c
                ranking.append((Fraction(right-left,right),-i))
                if 20*left<=19*right:
                    pass5|=1<<i
        pure=self.operation.startswith("q") or self.operation in ("rd","rh")
        period=32 if pass5 and not pure else 24
        winner=-max(ranking)[1] if ranking else -1
        self.events.append(dict(**(pulse|{"w":w}),period=period,winner=winner,valid=valid,pass5=pass5,counts_per_core=metrics))
        self.set_control(t,0,period,data)
        data["edge"]="resume"
        self.active=None

    def control(self,t,data):
        mode=self.operation
        self.clock[t]=data["cpu"]
        if not mode:
            return
        if self.active:
            pulse=self.active
            lag=t-pulse["t"]-G
            if lag==0:
                pulse["residual"]=self.residual(data)
            if mode=="hybrid" and lag in (20,50,100):
                i=pulse["target_cpu"]
                count=None if i<0 else data["cpu"][i][2]-self.clock[pulse["t"]+G][i][2]
                pulse["counts"][lag]=count
                if lag==100 or count is not None and count>=self.stop_targets:
                    self.close_pulse(t,data)
                else:
                    self.next_actions.add(pulse["t"]+G+({20:50,50:100}[lag]))
            elif mode!="hybrid" and lag==pulse["w"]:
                self.close_pulse(t,data)
        if t==0 or t%100!=0 or t==self.window:
            return
        if mode[0] in ("p","q"):
            if (t-100)%int(mode[1:])==0 and t+G+W<=self.window:
                self.start_pulse(t,data)
        elif mode in ("rd","rh"):
            if t in self.replay:
                if self.replay[t] not in (20,50,100):
                    raise ValueError("replay width")
                self.start_pulse(t,data,width=self.replay[t])
        else:
            high,cpu,ratios=self.trigger(t,data["cpu"])
            data["trigger"]=[int(high),cpu,ratios]
            if t>=self.until:
                if mode=="alert" and high:
                    self.until=t+COOLDOWN
                    self.set_control(t,0,32,data)
                    self.events.append(dict(t=t,w=0,period=32,valid=0,pass5=0,target_cpu=-1,residual=None))
                    data["edge"]="alert"
                elif high and mode!="alert" and t+G+100<=self.window:
                    self.until=t+COOLDOWN
                    self.start_pulse(t,data,cpu,self.fixed_width)
                else:
                    self.set_control(t,0,24,data)

    def capture(self,tick,marker=None,hard=False):
        t=(tick-self.start)//US
        data=self.sample(t,hard)
        self.control(t,data)
        self.file.write(json.dumps(data,separators=(",",":"))+"\n")
        self.rows+=1

    def advance(self,ticks,marker):
        now=(self.m5.curTick()-self.start)//US
        end=now+ticks//US
        while now<end:
            planned=[v for v in self.bounds|self.next_actions if now<v<end]
            target=min(planned,default=end)
            self.simulate_for((target-now)*US,marker)
            self.capture(self.start+target*US,hard=target==end)
            self.next_actions.discard(target)
            now=target
        return self.start+end*US

    def close(self):
        (self.out/"control_events.json").write_text(json.dumps(self.events,separators=(",",":"))+"\n")
        return super().close()
