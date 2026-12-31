#!/usr/bin/env python3
"""Check the primary row schema against a previously audited 5.7C original."""

from argparse import ArgumentParser
from itertools import dropwhile, takewhile

from audit57d import HERE, SOURCE_C, check, legacy, table
from compare_formal import compare_windows, stream


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--wave", default="test-C-B-original-01")
    cli.add_argument("--case", default="I40-H0-75-Joint")
    cli.add_argument("--output", required=True)
    args = cli.parse_args()
    evidence = (HERE / args.wave / args.case).resolve()
    check(evidence.is_relative_to(HERE), "test wave must be under reviewD")
    plan = table(SOURCE_C / "cases.csv")[args.case]
    matches = stream(SOURCE_C / "tables" / "windows.csv.gz")
    relevant = list(takewhile(lambda r: r["case"] == args.case,
                              dropwhile(lambda r: r["case"] != args.case, matches)))
    matches.close()
    fields, changes = compare_windows(args.case, relevant, evidence, plan)
    output = (HERE / args.output).resolve()
    check(output.parent == HERE, "test output must be a reviewD subdirectory")
    output.mkdir(exist_ok=False)
    legacy.dump(output, "status.csv", [dict(case=args.case, windows=len(relevant), fields=fields["windows"],
                                            differences=len(changes))])
    legacy.dump(output, "differences.csv", changes)
    check(not changes, "primary adapter and previously accepted tables differ", output)


if __name__ == "__main__":
    main()

