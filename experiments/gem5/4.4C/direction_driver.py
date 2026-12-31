"""Online 4.4C. Only reads current or past gem5 observations."""
from fractions import Fraction
import json

from probe_reference import ProbeDriver, US

E0,E1=1,2
PROBED=("active","neutral","probe")
PROBE_TIMES=(10,60,70,120,130,180,190,240)
CPU_SAMPLE=(10,60,70,120,130,180,190,240)


def consensus(votes):
    kinds=set(votes)-{"a"}
    return next(iter(kinds)) if len(kinds)==1 else "a"


class DirectionDriver(ProbeDriver):
    def __init__(self, simulator, simulate_for, system, cpus, npus, streams, budget, args, out):
        args.probe_mode="regression"
        super().__init__(simulator,simulate_for,system,cpus,npus,streams,budget,args,out)
        self.operation=args.direction_mode
        self.window=args.roi_ticks//US
        self.out=out
        self.active_samples={}
        self.previous_banks=None
        self.choice="a"
        self.events=0
        self.edge_log=(out/"edges.jsonl").open("w",buffering=65536)
        self.vote_log=(out/"votes.jsonl").open("w",buffering=65536)
        self.reference_sources=[self.sources.index(x) for x in
            ("cpu0.data","cpu1.data","cpu2.data","cpu3.data","npu0","npu1")]
        self.cuts=set()
        if self.operation:
            for start in range(0,self.window,1000):
                if self.operation in PROBED:
                    self.cuts.update(start+v for v in PROBE_TIMES)
                    first=240
                else:
                    first=0
                if self.operation!="probe":
                    for v in range(first,1000,20):
                        self.cuts.add(start+v)
                        self.cuts.add(start+v+(5 if self.operation=="both" else 10))

    def take_cpu(self):
        return [[int(inst.value),int(cycles.value),*cpu.dcache.readTargetSnapshot()]
                for cpu,(inst,cycles) in zip(self.cpus,self.cpu_stats,strict=True)]

    def vectors(self,bank_rows):
        result=[[0]*16 for _ in range(6)]
        by_id={v:i for i,v in enumerate(self.reference_sources)}
        for q,rw,rank,bank,scheduled,*_ in zip(*([iter(bank_rows)]*14),strict=True):
            i=by_id.get(q)
            if i is not None and (i>=4 or rw==0):
                result[i][rank*8+bank]+=scheduled
        return result

    def bank_decision(self,k,current):
        assert self.previous_banks is not None
        counts=[[a-b for a,b in zip(u,v,strict=True)]
                for u,v in zip(current,self.previous_banks,strict=True)]
        assert min(min(row) for row in counts)>=0
        v0,v1=counts[4:]
        n0,n1=sum(v0),sum(v1)
        votes=[]
        for v in counts[:4]:
            n=sum(v)
            x=sum(c*(a*n1-b*n0) for c,a,b in zip(v,v0,v1,strict=True))
            denominator=n*n0*n1
            votes.append("a" if min(n,n0,n1)<32 else
                         "0" if 4*x>denominator else "1" if 4*x< -denominator else "a")
        self.choice=consensus(votes)
        self.write_vote(dict(k=k,vectors=counts,votes=votes,choice=self.choice))

    def residual(self,i,tick):
        npu=self.npus[i].probeDmaSnapshot()
        mem=self.ctrl.probeMemorySnapshot()
        q=self.reference_sources[4+i]
        parts=[mem[4+(q*2+d)*9:4+(q*2+d+1)*9] for d in (0,1)]
        return [npu[0],npu[1],*(p[0] for p in parts),*(max(0,p[2]-tick) for p in parts)]

    def write_vote(self,data):
        self.vote_log.write(json.dumps(data,separators=(",",":"))+"\n")

    def probe_decision(self,k):
        first=k%2
        samples=self.active_samples
        rows=[[],[]]
        for i in range(4):
            values=[]
            for seq in range(2):
                windows=(10,60,70,120) if seq==0 else (130,180,190,240)
                a,b,c,d=(samples[t][i] for t in windows)
                values.append([b[0]-a[0],d[0]-c[0],b[2]-a[2],d[2]-c[2]])
            rows[first].append(values[0])
            rows[1-first].append(values[1])
        by_core=[a+b for a,b in zip(*rows,strict=True)]
        votes=[]
        for a,b,c,d,e,f,g,h in by_core:
            if min(a,b,e,f)<=0 or min(c,d,g,h)<32:
                votes.append("a")
                continue
            x,y=Fraction(b-a,b),Fraction(f-e,f)
            votes.append("0" if x>=Fraction(1,20) and x-y>Fraction(1,100) else
                         "1" if y>=Fraction(1,20) and y-x>Fraction(1,100) else "a")
        decision=consensus(votes)
        self.choice=decision if self.operation=="active" else "a"
        self.write_vote(dict(k=k,cpu=by_core,votes=votes,choice=decision,applied=self.choice,
                             residual=[samples["res0"],samples["res1"]]))
        samples.clear()

    def mask_at(self,t):
        k,v=divmod(t,1000)
        mode=self.operation
        if not mode:
            return 0
        if mode in PROBED:
            if v<240:
                return (1<<(k%2)) if 60<=v<120 else (1<<(1-k%2)) if 180<=v<240 else 0
            if mode=="probe":
                return 0
        if mode=="both":
            return 3 if v%20<5 else 0
        if v%20>=10:
            return 0
        if mode in ("one0","one1"):
            return 1<<int(mode[-1])
        direction=int(self.choice) if mode in ("bank","active") and self.choice!="a" else (v//20)%2
        return 1<<direction

    def capture(self,tick,marker=None,hard=False):
        t=(tick-self.start)//US
        assert tick==self.start+t*US==self.m5.curTick()
        k,v=divmod(t,1000)
        gate=list(self.budget.probeGateSnapshot())
        cpu=self.take_cpu() if hard or self.operation in PROBED and v in CPU_SAMPLE else None
        banks=self.ctrl.probeBankSnapshot() if hard else None
        if self.operation=="bank" and hard:
            if v==900 or v==0 and 0<t<self.window:
                current=self.vectors(banks)
                if v==900:
                    self.previous_banks=current
                else:
                    self.bank_decision(k,current)
        residual=None
        if self.operation in PROBED and v in CPU_SAMPLE:
            self.active_samples[v]=cpu
            if v in (70,190):
                device=k%2 if v==70 else 1-k%2
                residual=self.residual(device,tick)
                self.active_samples[f"res{device}"]=residual
            if v==240:
                self.probe_decision(k)
        after=gate[1]
        if t<self.window:
            after=self.mask_at(t)
            if after!=gate[1]:
                self.budget.setProbeGate(after,False)
                post=list(self.budget.probeGateSnapshot())
                assert post[1]==after and not post[2] and post[3:]==gate[3:] and post[:1]==gate[:1]
        if self.operation:
            self.edge_log.write(json.dumps([t,gate,after,cpu if v in CPU_SAMPLE else None,residual],
                                           separators=(",",":"))+"\n")
            self.events+=1
        if hard:
            raw=dict(tick=tick,edge="",gate=gate,after=[after,0],after_period=gate[5],cpu=cpu,
                     npu=[npu.probeDmaSnapshot() for npu in self.npus],
                     stream=[stream.snapshot() for stream in self.streams],
                     memory=self.ctrl.probeMemorySnapshot(),banks=banks,evict=self.ctrl.probeEvictions())
            assert tick==gate[0]==raw["memory"][0]
            self.file.write(json.dumps(raw,separators=(",",":"))+"\n")
            self.rows+=1

    def advance(self,ticks,marker):
        now=(self.m5.curTick()-self.start)//US
        end=now+ticks//US
        for t in range(now+1,end+1):
            if t==end or t in self.cuts:
                assert self.simulate_for((self.start+t*US)-self.m5.curTick(),marker)==self.start+t*US
                self.capture(self.start+t*US,hard=t==end)
        return self.start+end*US

    def close(self):
        self.edge_log.close()
        self.vote_log.close()
        return super().close()
