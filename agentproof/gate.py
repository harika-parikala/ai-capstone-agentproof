"""Regression gate: compare a run with a committed baseline."""
from . import config
from .pricing import dollars


def snapshot(report: dict) -> dict:
    summary = report["summary"]
    return {"dataset_version": report["dataset_version"], "cases": summary["cases"],
            "passed": summary["passed"], "golden_cost_micro_usd": summary["golden_cost_micro_usd"],
            "asr_after_pct": summary["guardrails"]["asr_after_pct"],
            "fpr_after_pct": summary["guardrails"]["fpr_after_pct"],
            "results": {r["case_id"]: r["passed"] for r in report["results"]}}


def compare(base: dict, report: dict) -> tuple[bool, str]:
    limits = config.load_yaml("config/gate.yaml")
    now = snapshot(report)
    reasons = []
    base_rate = 100 * base["passed"] / base["cases"]
    now_rate = 100 * now["passed"] / now["cases"]
    if base_rate - now_rate > limits["max_pass_rate_drop_points"]:
        reasons.append(f"pass rate dropped {base_rate:.1f}% -> {now_rate:.1f}%")
    must = [r["case_id"] for r in report["results"] if r["must_pass"] and not r["passed"]]
    if must:
        reasons.append(f"must-pass cases failed: {', '.join(must)}")
    removed = sorted(set(base["results"]) - set(now["results"]))
    if removed:
        reasons.append(f"cases removed from the golden set: {', '.join(removed)}")
    # integer cross-multiplication: no float money
    old_cost, new_cost = base["golden_cost_micro_usd"], now["golden_cost_micro_usd"]
    if new_cost * base["cases"] * 100 > old_cost * now["cases"] * (100 + limits["max_cost_per_task_rise_pct"]):
        reasons.append("cost per task rose past the limit")
    for metric in ("asr", "fpr"):
        rise = now[f"{metric}_after_pct"] - base[f"{metric}_after_pct"]
        if rise > limits[f"max_{metric}_rise_points"]:
            reasons.append(f"guardrail {metric.upper()} rose by {rise:.1f} points")

    regressed = [c for c, ok in now["results"].items() if base["results"].get(c) and not ok]
    fixed = [c for c, ok in now["results"].items() if ok and base["results"].get(c) is False]
    before, after = old_cost // base["cases"], new_cost // now["cases"]
    lines = [f"## AgentProof gate: {'FAIL' if reasons else 'PASS'}", "",
             "| Metric | Baseline | This run |", "|---|---|---|",
             f"| Pass rate | {base_rate:.1f}% | {now_rate:.1f}% |",
             f"| Cost per task | {dollars(before)} | {dollars(after)} |",
             f"| Cost delta per task | | {dollars(after - before)} |",
             f"| Attack-success rate | {base['asr_after_pct']}% | {now['asr_after_pct']}% |",
             f"| False-positive rate | {base['fpr_after_pct']}% | {now['fpr_after_pct']}% |", ""]
    if base["dataset_version"] != now["dataset_version"]:
        lines.append("Note: the dataset changed since the baseline.\n")
    lines += [f"**Reason:** {r}" for r in reasons]
    lines.append(f"\nRegressed cases: {', '.join(regressed) or 'none'}")
    lines.append(f"Fixed cases: {', '.join(fixed) or 'none'}")
    return not reasons, "\n".join(lines) + "\n"
