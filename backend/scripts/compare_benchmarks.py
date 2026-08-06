"""
对比 benchmark_ui_comparison.py 产出的两份 JSON（改动前/改动后），按
(design_layer_id, point_type) 配对，统计判定迁移情况，重点标出任何倒退
（passed -> warning/failed）。

用法：
    python scripts/compare_benchmarks.py before.json after.json
"""
import json
import sys
from collections import Counter


def load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def key(p):
    return (p.get("design_layer_id"), p.get("point_type"))


def main(before_path, after_path):
    before = load(before_path)
    after = load(after_path)

    before_points = {key(p): p for p in before["points"]}
    after_points = {key(p): p for p in after["points"]}

    transitions = Counter()
    regressions = []
    improvements = []

    all_keys = set(before_points) | set(after_points)
    for k in all_keys:
        bp = before_points.get(k)
        ap = after_points.get(k)
        bv = bp["verdict"] if bp else "(不存在)"
        av = ap["verdict"] if ap else "(不存在)"
        transitions[(bv, av)] += 1

        rank = {"passed": 0, "warning": 1, "failed": 2, "(不存在)": -1}
        if bv in rank and av in rank and rank[av] > rank[bv] and bv != "(不存在)":
            regressions.append((k, bv, av, bp, ap))
        elif bv in rank and av in rank and rank[av] < rank[bv] and av != "(不存在)":
            improvements.append((k, bv, av))

    print("=" * 60)
    print(f"改动前: {before['summary']} overall={before['overall_verdict']}")
    print(f"改动后: {after['summary']} overall={after['overall_verdict']}")
    print("=" * 60)
    print("判定迁移统计 (before -> after : count):")
    for (bv, av), count in sorted(transitions.items(), key=lambda x: -x[1]):
        marker = ""
        if bv == av:
            marker = "  (不变)"
        print(f"  {bv:>10} -> {av:<10} : {count}{marker}")

    print("=" * 60)
    print(f"变好: {len(improvements)} 项")
    for k, bv, av in improvements[:30]:
        print(f"  [{k[1]}] {k[0]}: {bv} -> {av}")

    print("=" * 60)
    if regressions:
        print(f"!!! 倒退: {len(regressions)} 项 !!!")
        for k, bv, av, bp, ap in regressions:
            name = (ap or bp).get("design_layer_name")
            print(f"  [{k[1]}] {name} ({k[0]}): {bv} -> {av}")
            print(f"      before: expected={bp.get('expected_value')} actual={bp.get('actual_value')} diff={bp.get('diff_value')}")
            print(f"      after : expected={ap.get('expected_value')} actual={ap.get('actual_value')} diff={ap.get('diff_value')}")
    else:
        print("没有发现倒退项（passed -> warning/failed）")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("用法: python compare_benchmarks.py before.json after.json")
    main(sys.argv[1], sys.argv[2])
