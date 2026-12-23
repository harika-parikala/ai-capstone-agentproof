"""agentproof command line. Exit codes: 0 ok, 1 gate failed, 2 could not run."""
import argparse
import json
import os
import sys
from pathlib import Path

from sqlalchemy import select

from . import accounts, budget, calibration, db, evals, gate, guardrails, reports, worker

DEMO_KEY = "demo-key"  # local demo only; override with DEMO_API_KEY


def _run(args) -> dict:
    db.migrate()
    tenant_id = accounts.ensure_tenant("ci", os.urandom(16).hex(), 1_000_000_000)
    run_id, _ = evals.create_run(tenant_id, args.suite, args.seed, args.prompt)
    worker.process(run_id)
    report = reports.build(tenant_id, run_id)
    if report["status"] != "succeeded":
        raise RuntimeError(report["error"])
    return report


def _budget(args) -> None:
    """Show a tenant's budget, or set this month's limit."""
    db.migrate()
    with db.session() as s:
        tenant_id = s.scalar(select(db.Tenant.id).where(db.Tenant.name == args.tenant))
        if tenant_id is None:
            raise ValueError(f"no tenant named '{args.tenant}' (run seed first)")
        if args.limit_micro is not None:
            if args.limit_micro < 0:
                raise ValueError("limit cannot be negative")
            accounts.set_budget(s, tenant_id, args.limit_micro)
            s.flush()
        state = budget.status(s, tenant_id)
    prompt = (evals.config.ROOT / "prompts/support_v1.txt").read_text(encoding="utf-8")
    state["next_default_run"] = evals.estimate("support", prompt, 42)
    print(json.dumps({f"{k}_micro_usd": v for k, v in state.items()}, indent=2))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="agentproof")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("run", "baseline"):
        p = sub.add_parser(name)
        p.add_argument("--suite", default="support")
        p.add_argument("--seed", type=int, default=42)
        p.add_argument("--prompt", default=os.getenv("AGENT_PROMPT", "support_v1"))
        if name == "run":
            p.add_argument("--baseline", default="main", help="name under baselines/")
            p.add_argument("--baseline-file")
            p.add_argument("--report", default="gate-report.md")
        else:
            p.add_argument("--name", default="main")
    b = sub.add_parser("budget", help="show or set a tenant budget")
    b.add_argument("--tenant", default="demo")
    b.add_argument("--limit-micro", type=int, help="new limit in micro-dollars")
    sub.add_parser("migrate")
    sub.add_parser("seed")
    sub.add_parser("label")
    sub.add_parser("calibrate")
    args = parser.parse_args(argv)
    guardrails.setup_logging()
    root = Path(__file__).resolve().parent.parent

    try:
        if args.command == "budget":
            _budget(args)
        elif args.command == "migrate":
            db.migrate()
        elif args.command == "seed":
            db.migrate()
            accounts.ensure_tenant("demo", os.getenv("DEMO_API_KEY", DEMO_KEY), 5_000_000)
            cases, redteam, version = evals.dataset("support")
            print(f"Seeded tenant 'demo' (budget $5.000000). Dataset {version}: {len(cases)} cases, "
                  f"{len(redteam['attacks'])} attacks, {len(redteam['benign'])} benign.")
        elif args.command == "label":
            items = calibration.load_items()
            for item in items:
                if item["human_label"] in ("pass", "fail"):
                    continue
                print(f"\n[{item['id']}] Customer: {item['input']}\nExpected: {item['expected']}\n"
                      f"Reply:    {item['reply']}")
                answer = ""
                while answer not in ("p", "f", "q"):
                    answer = input("pass, fail or quit? [p/f/q] ").strip().lower()
                if answer == "q":
                    break
                item["human_label"] = "pass" if answer == "p" else "fail"
                calibration.save_items(items)
        elif args.command == "calibrate":
            print(json.dumps(calibration.calibrate(), indent=2))
        elif args.command == "baseline":
            report = _run(args)
            path = root / "baselines" / f"{args.suite}.{args.name}.json"
            path.write_text(json.dumps(gate.snapshot(report), indent=2) + "\n")
            print(f"Wrote {path.relative_to(root)}: {report['summary']['pass_rate_pct']}% pass")
        else:
            path = Path(args.baseline_file or root / "baselines" / f"{args.suite}.{args.baseline}.json")
            base = json.loads(path.read_text())
            report = _run(args)
            ok, text = gate.compare(base, report)
            Path(args.report).write_text(text)
            print(text)
            return 0 if ok else 1
    except (OSError, ValueError, RuntimeError, evals.BadRequest, budget.Refused) as error:
        print(f"error: {guardrails.redact(str(error))[0]}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
