"""Count published results separately from control, support, and reuse receipts."""
from audit_originals import HERE, ROOT, SPECS, records, choose, write, frozen_launches

def main():
    result=[]
    for spec in SPECS:
        batch=ROOT/spec["batch"]
        rows=list(records(batch/"summary.csv"))
        latest={raw["case"] for raw in frozen_launches(spec) if
                choose(raw,"accepted","selected")=="1"}
        def role(row):
            if any(str(row.get(k,"")).lower() in ("regression","smoke","functional","probe-check") for k in ("kind","mode","role")):
                return "support"
            if any(str(row.get(k,"")).lower() in ("cpu-only","baseline","u","cpu_only") for k in ("mode","arm","role","kind")):
                return "baseline"
            return "mixed"
        mixed=[r for r in rows if role(r)=="mixed"]
        baseline=sum(role(r)=="baseline" for r in rows)
        support=sum(role(r)=="support" for r in rows)
        reference=sum(r["case"] not in latest for r in rows)
        metric=next((m for m in ("quality_pass","joint_pass") if m in rows[0]),"")
        passing=sum(r.get(metric,"").lower() in ("1","true") for r in mixed) if metric else ""
        losses=sum(int(r.get("isp_loss") or 0)>0 or int(r.get("display_loss") or 0)>0 for r in mixed)
        result.append((spec["stage"],len(rows),len(mixed),baseline,support,reference,passing,losses,metric))
    write(HERE/"core_summary.csv","stage,summary_rows,mixed_rows,baseline_rows,support_rows,reused_or_alias_rows,joint_pass,media_loss_cases,pass_field",result)

if __name__=="__main__":
    main()
