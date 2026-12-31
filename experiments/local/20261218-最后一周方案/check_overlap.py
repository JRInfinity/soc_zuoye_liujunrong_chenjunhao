"""用 4.4C 的既有计数复算候选信号。只读旧数据，不模拟新策略的结果。"""
import csv
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / "20261216-调度算法验证" / "实测与复核"


def read(rel):
    with (ROOT / rel).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def score(cores, devices):
    # 每台设备的分布单独归一，避免某台少发后直接改变其权重。
    def dot(a, b):
        assert len(a) == len(b) == 16
        return sum(x*y for x, y in zip(a, b)) / (sum(a)*sum(b))

    if min(map(sum, devices)) < 32:
        raise ValueError("设备服务样本不足")
    pairs = [(dot(c, devices[0]), dot(c, devices[1])) for c in cores if sum(c) >= 32]
    if not pairs:
        raise ValueError("无有效 CPU 核")
    votes = {str(int(a < b)) for a, b in pairs if abs(a-b) > 0.25}
    return (max((a+b)/2 for a, b in pairs), max(abs(a-b) for a, b in pairs),
            next(iter(votes)) if len(votes) == 1 else 'a', len(pairs))


def main():
    cases = read("复算/44C/逐例指标.csv")
    by_id = {r["case"]: r for r in cases}
    assert len(cases) == len(by_id) == 260
    details = []
    for row in read("data/44C/bank_votes.csv"):
        def vector(key):
            return list(map(int, row[key].split("|")))
        result = score([vector(f"c{i}") for i in range(4)], [vector("n0"), vector("n1")])
        assert result[2] == row["choice"]
        key = row["case"]
        details.append(["bank_100us", key, by_id[key]["series"], int(row["k"]), *result])
    assert len({(r[1], r[3]) for r in details}) == len(details) == 780

    # 另一种策略的全窗表只提供两个指针核，不能代替四核逐段反馈。
    long = defaultdict(dict)
    for row in read("复算/44C/固定28的实测服务落点.csv"):
        counts = [int(row[f"rank{rank}_bank{bank}"]) for rank in range(2) for bank in range(8)]
        assert sum(counts) == int(row["scheduled"])
        long[row["case"]][row["subject"]] = counts
    assert len(long) == 20
    for key, v in long.items():
        result = score([v["cpu0.data"], v["cpu2.data"]], [v["npu0"], v["npu1"]])
        details.append(["fixed28_40ms", key, by_id[key]["series"], "", *result])
    with (HERE / "重合度复算.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["来源", "原例", "布局", "轮次", "最大平均重合度", "最大重合度差绝对值", "按原规则投票", "有效核数"])
        w.writerows(details)
    print("信号来源 布局 样本数 最小值 中位数 最大值 原规则票数 有效核数分布")
    for src in ["bank_100us", "fixed28_40ms"]:
        for group in ["O", "SD", "HD"]:
            part = [r for r in details if r[0] == src and r[2] == group]
            x = [r[4] for r in part]
            print(src, group, len(x), *(round(t, 6) for t in (min(x), median(x), max(x))),
                  dict(Counter(r[6] for r in part)), dict(Counter(r[7] for r in part)))
    print("各固定档在 O、SD、HD 下的达标输入数")
    for period in [24, 28, 32, 36, 40]:
        p = [r for r in cases if r["mode"] == f"fixed{period}"]
        assert len(p) == 20
        for r in p:
            assert int(r["target"]) == (int(r["primary"]) == 1 and int(r["low"]) <= 40)
        print(period, [sum(int(r["target"]) for r in p if r["series"] == g) for g in ["O", "SD", "HD"]])


if __name__ == "__main__":
    main()
