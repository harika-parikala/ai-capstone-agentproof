"""Background job: a table-backed queue with retries and a failure alert. One worker process."""
import json
import logging
import os
import threading
import time
import urllib.request

from sqlalchemy import select, update

from . import config, db, evals
from .guardrails import redact

log = logging.getLogger("agentproof.worker")


def alert(run_id: int, message: str) -> None:
    with db.session() as s:
        s.add(db.Alert(run_id=run_id, message=message))
    log.error("ALERT eval run %s failed: %s", run_id, message)
    if url := os.getenv("ALERT_WEBHOOK_URL"):
        try:
            body = json.dumps({"text": f"AgentProof run {run_id} failed: {message}"}).encode()
            urllib.request.urlopen(urllib.request.Request(url, body, {"Content-Type": "application/json"}), timeout=10)
        except OSError:
            log.error("alert webhook could not be reached")


def process(run_id: int, backoff: float = 0.5) -> str:
    with db.session() as s:
        claimed = s.execute(update(db.EvalRun).where(db.EvalRun.id == run_id, db.EvalRun.status == "queued")
                            .values(status="running")).rowcount
    if not claimed:
        return "skipped"
    message = ""
    for attempt in range(1, config.JOB_MAX_ATTEMPTS + 1):
        try:
            with db.session() as s:
                s.get(db.EvalRun, run_id).attempts = attempt
            evals.execute(run_id)
            return "succeeded"
        except Exception as error:  # a job must record any failure
            message = redact(f"{type(error).__name__}: {error}")[0][:500]
            log.warning("run %s attempt %s failed: %s", run_id, attempt, message)
            if attempt < config.JOB_MAX_ATTEMPTS:
                time.sleep(backoff * attempt)
    with db.session() as s:
        run = s.get(db.EvalRun, run_id)
        run.status, run.error, run.reserved_micro = "failed", message, 0
    alert(run_id, message)
    return "failed"


def loop(stop: threading.Event) -> None:
    with db.session() as s:  # recover runs interrupted by a restart
        s.execute(update(db.EvalRun).where(db.EvalRun.status == "running").values(status="queued"))
    while not stop.is_set():
        try:
            with db.session() as s:
                run_id = s.scalar(select(db.EvalRun.id).where(db.EvalRun.status == "queued")
                                  .order_by(db.EvalRun.id).limit(1))
            if run_id:
                process(run_id)
                continue
        except Exception:
            log.exception("worker loop error")
        stop.wait(0.5)
