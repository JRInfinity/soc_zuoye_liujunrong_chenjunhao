"""Recalculate eligibility and paired throughput from the published gem5 summaries."""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "results"
POLICIES = ("F40", "P40", "P12", "Zero20", "Multi12")
WIDTHS = (0, 4, 12, 20)


def read(name):
    with (ROOT / (name + ".csv")).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def check(ok, label):
    if not ok:
        raise ValueError("Inconsistent experiment data: " + str(label))


def index(name, field="case"):
    rows = read(name)
    result = {row[field]: row for row in rows}
    check(len(rows) == len(result), name + " duplicates")
    return result


def passes(row, baseline, limit=40):
    # Each paired run has the same duration and core frequency.
    cpu = all(10 * int(row[f"i{i}"]) >= 9 * int(baseline[f"i{i}"]) > 0
              for i in range(4))
    return (cpu and int(row["low"]) <= limit
            and int(row["isp"]) == 0 and int(row["display"]) == 0)


def audit():
    inputs = index("inputs", "input")
    runs = index("summary")
    widths = index("widths")
    branches = index("branches")
    check(len(inputs) == 24 and len(runs) == 144, "matrix size")
    check(set(runs) == {f"{k}-{p}" for k in inputs for p in ("U", *POLICIES)}, "cases")
    check(set(widths) == {f"{k}-{p}" for k in inputs for p in POLICIES[1:]}, "width cases")
    check(set(branches) == {k + "-Multi12" for k in inputs}, "branch cases")
    accepted = {p: set() for p in POLICIES}
    for key, scenario in inputs.items():
        stem, hz = key.rsplit("-", 1)
        check(hz in ("75", "90") and scenario["hz"] == hz, key)
        mate = inputs[stem + ("-75" if hz == "90" else "-90")]
        check(scenario["U"] == key + "-U", key)
        baseline = runs[scenario["U"]]
        for i in range(4):
            check(scenario[f"ui{i}"] == baseline[f"i{i}"] == mate[f"ui{i}"], key)
        for policy in POLICIES:
            case = key + "-" + policy
            row = runs[case]
            check(int(row["tiles"]) == int(row["n0"]) + int(row["n1"]), case)
            check(0 <= int(row["low"]) <= 400, case)
            check(int(row["isp"]) == int(row["display"]) == 0, case)
            for cap in (20, 40, 80):
                check(int(passes(row, baseline, cap)) == int(row[f"pass{cap}"]), case)
            if passes(row, baseline):
                accepted[policy].add(key)

    for case, w in widths.items():
        check(sum(int(w[f"width{d}"]) for d in WIDTHS) == 400, case)
        check(sum(d * 5 * int(w[f"width{d}"]) for d in WIDTHS)
              == int(w["mask0_us"]) + int(w["mask1_us"]), case)
    for case, row in branches.items():
        # In these runs all 395 post-startup decisions had sufficient samples.
        check(int(row["missing"]) == 0, case)
        check(sum(int(row[k]) for k in ("no_match", "zero", "ordinary", "multi", "dense"))
              == 395, case)
        for reason, d in (("ordinary", 4), ("multi", 12), ("dense", 20)):
            check(row[reason] == widths[case][f"width{d}"], case)

    dynamic = {k for k, x in inputs.items() if x["stratum"] == "dynamic"}
    phase = read("phase")
    check({r["case"] for r in phase} ==
          {k + "-" + p for k in dynamic for p in POLICIES[2:]}, "phase cases")
    for case in {r["case"] for r in phase}:
        rows = [r for r in phase if r["case"] == case]
        check(len(rows) == 3 and {r["state"] for r in rows} == {"chase", "compute", "mixed"}, case)
        check(sum(int(r["n"]) for r in rows) == 400, case)
        for col, name in (("low", "low"), ("tiles0", "n0"), ("tiles1", "n1")):
            check(sum(int(r[col]) for r in rows) == int(runs[case][name]), case)
    latency = read("latency")
    check(len(latency) == 2 * len(dynamic) and
          {(r["case"], r["direction"]) for r in latency} ==
          {(k + "-Multi12", d) for k in dynamic for d in ("compute", "chase")}, "switches")
    for row in latency:
        check(sum(int(row[k]) for k in ("observed", "already", "missing")) == int(row["n"]),
              row["case"])
    return inputs, runs, accepted, latency


def main():
    inputs, runs, accepted, latency = audit()
    print(f"Verified {len(inputs)} conditions, {len(runs)} runs, 120 policy scores")
    print("Policy       75Hz    90Hz    total")
    for policy, keys in accepted.items():
        counts = [sum(inputs[k]["hz"] == hz for k in keys) for hz in ("75", "90")]
        print(f"{policy:10} {counts[0]:3}/12  {counts[1]:3}/12   {len(keys):2}/24")
    final = accepted["Multi12"]
    for ref in ("P12", "Zero20"):
        common = final & accepted[ref]
        a, b = (sum(int(runs[k + "-" + p]["tiles"]) for k in common)
                for p in (ref, "Multi12"))
        print(f"{ref} -> Multi12: {len(common)} common, {len(final - accepted[ref])} gained, "
              f"{len(accepted[ref] - final)} lost, tiles {a} -> {b} ({(b-a)/a:+.2%})")
    print("Multi12 failures:", ", ".join(sorted(set(inputs) - final)))
    n, observed = (sum(int(r[field]) for r in latency) for field in ("n", "observed"))
    print(f"Switches with an observed grant effect: {observed}/{n}")


if __name__ == "__main__":
    main()
