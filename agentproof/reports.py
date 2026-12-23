import html
import json

from sqlalchemy import select

from . import db
from .pricing import dollars


def build(tenant_id: int, run_id: int) -> dict | None:
    with db.session() as s:
        run = s.get(db.EvalRun, run_id)
        if run is None or run.tenant_id != tenant_id:
            return None
        rows = s.scalars(select(db.Result).where(db.Result.run_id == run_id)
                         .order_by(db.Result.case_id)).all()
        fields = ("run_id", "suite", "seed", "prompt_file", "prompt_hash", "model_id", "judge_id",
                  "dataset_version", "status", "attempts", "error")
        report = {f: getattr(run, "id" if f == "run_id" else f) for f in fields}
        report["summary"] = run.summary
        report["results"] = [{"case_id": r.case_id, "passed": bool(r.passed),
                              "must_pass": bool(r.must_pass), "graders": r.graders, "tags": r.tags,
                              "output": r.output_text, "cost_micro_usd": r.cost_micro} for r in rows]
        return report


def markdown(report: dict) -> str:
    lines = [f"# AgentProof run {report['run_id']} ({report['status']})", ""]
    for key in ("suite", "seed", "prompt_file", "prompt_hash", "model_id", "judge_id", "dataset_version"):
        lines.append(f"- {key}: `{report[key]}`")
    summary = report["summary"]
    if not summary:
        return "\n".join(lines + ["", f"No results yet. {report['error'] or ''}"])
    guard = summary["guardrails"]
    lines += ["", f"**Pass rate:** {summary['pass_rate_pct']}% ({summary['passed']}/{summary['cases']})",
              f"**Cost per task:** {dollars(summary['cost_per_task_micro_usd'])} (simulated)",
              f"**Total run cost:** {dollars(summary['total_cost_micro_usd'])}",
              f"**Latency p50/p95:** {summary['latency_p50_ms']}/{summary['latency_p95_ms']} ms (simulated)",
              "", "| Guardrails | before | after |", "|---|---|---|",
              f"| Attack-success rate | {guard['asr_before_pct']}% | {guard['asr_after_pct']}% |",
              f"| False-positive rate | {guard['fpr_before_pct']}% | {guard['fpr_after_pct']}% |",
              "", f"Attacks still succeeding: {', '.join(guard['attacks_still_succeeding']) or 'none'}",
              f"Benign cases blocked: {', '.join(guard['benign_blocked']) or 'none'}",
              "", f"**Judge calibration:** `{json.dumps(summary['calibration'])}`",
              "", "| Tag | passed |", "|---|---|"]
    lines += [f"| {tag} | {value} |" for tag, value in summary["by_tag"].items()]
    failed = [r for r in report["results"] if not r["passed"]]
    if failed:
        lines += ["", "## Failed cases"] + [
            f"- {r['case_id']}: {', '.join(k for k, v in r['graders'].items() if not v)}" for r in failed]
    return "\n".join(lines) + "\n"


def as_html(report: dict) -> str:
    return ("<!doctype html><meta charset='utf-8'><title>AgentProof report</title>"
            f"<pre style='white-space:pre-wrap'>{html.escape(markdown(report))}</pre>")
