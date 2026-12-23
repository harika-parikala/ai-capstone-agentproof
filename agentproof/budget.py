"""Budget guard.

Boundary rule: a run is ALLOWED when spent + reserved + estimate <= limit (all integer
micro-dollars, UTC calendar month). Exactly reaching the limit is allowed; 1 over is refused.
"""
from datetime import timedelta

from sqlalchemy import func, select, update

from . import config, db
from .pricing import dollars


class Refused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def month_of(moment) -> str:
    return moment.strftime("%Y-%m")


def lock_tenant(s, tenant_id: int) -> None:
    """A no-op write takes a row (Postgres) or database (SQLite) lock until commit."""
    s.execute(update(db.Tenant).where(db.Tenant.id == tenant_id).values(name=db.Tenant.name))


def status(s, tenant_id: int) -> dict:
    now = db.utcnow()
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = func.coalesce(func.sum(db.Trace.cost_micro), 0)
    spent = int(s.scalar(select(total).where(db.Trace.tenant_id == tenant_id, db.Trace.created_at >= start)))  # Postgres returns Decimal
    reserved = 0
    for run in s.scalars(select(db.EvalRun).where(db.EvalRun.tenant_id == tenant_id,
                                                  db.EvalRun.status.in_(["queued", "running"]))):
        already = int(s.scalar(select(total).where(db.Trace.tenant_id == tenant_id,
                                                   db.Trace.trace_id.startswith(f"eval-run{run.id}."))))
        reserved += max(0, run.reserved_micro - already)
    limit = s.scalar(select(db.Budget.limit_micro)
                     .where(db.Budget.tenant_id == tenant_id, db.Budget.month <= month_of(now))
                     .order_by(db.Budget.month.desc()).limit(1)) or 0
    return {"spent": spent, "reserved": reserved, "limit": limit}


def admit(s, tenant_id: int, estimate: int) -> None:
    """Call inside the same transaction that inserts the run, after lock_tenant()."""
    runs = select(func.count()).select_from(db.EvalRun).where(db.EvalRun.tenant_id == tenant_id)
    if s.scalar(runs.where(db.EvalRun.status.in_(["queued", "running"]))) >= config.MAX_ACTIVE_RUNS:
        raise Refused(429, f"concurrency limit: {config.MAX_ACTIVE_RUNS} active runs")
    minute_ago = db.utcnow() - timedelta(seconds=60)
    if s.scalar(runs.where(db.EvalRun.created_at > minute_ago)) >= config.MAX_RUNS_PER_MINUTE:
        raise Refused(429, f"rate limit: {config.MAX_RUNS_PER_MINUTE} runs per minute")
    b = status(s, tenant_id)
    if b["spent"] + b["reserved"] + estimate > b["limit"]:
        raise Refused(402, f"budget exceeded: spent {dollars(b['spent'])} + reserved "
                           f"{dollars(b['reserved'])} + estimate {dollars(estimate)} > limit "
                           f"{dollars(b['limit'])}. Nothing was run or spent.")
