"""HTTP layer only: validation, auth and status codes."""
import os
import threading
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, StrictInt

from . import accounts, budget, db, evals, guardrails, reports, tracing, worker

MAX_BODY = 1_000_000


@asynccontextmanager
async def lifespan(app: FastAPI):
    guardrails.setup_logging()
    db.migrate()
    stop = threading.Event()
    thread = None
    if os.getenv("WORKER", "on") == "on":
        thread = threading.Thread(target=worker.loop, args=(stop,), daemon=True)
        thread.start()
    yield
    stop.set()
    if thread:
        thread.join(timeout=5)


app = FastAPI(title="AgentProof", lifespan=lifespan)


class BodyLimit:
    """Reject large bodies, and text the database cannot store, before parsing."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        body, more = b"", True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > MAX_BODY:
                return await JSONResponse({"error": "body too large"}, 413)(scope, receive, send)
        if body:
            import json
            try:
                text = json.dumps(json.loads(body), ensure_ascii=False)
                text.encode("utf-8")
                if "\\u0000" in text:
                    raise ValueError
            except (ValueError, RecursionError):
                return await JSONResponse({"error": "body must be valid JSON with valid text"}, 422)(scope, receive, send)
        sent = False

        async def replay():
            nonlocal sent
            if sent:
                return await receive()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.inner(scope, replay, send)


app.add_middleware(BodyLimit)


@app.exception_handler(RequestValidationError)
async def invalid(_: Request, error: RequestValidationError):
    # never echo the input back: it may hold PII
    details = [{"field": guardrails.redact(".".join(str(p) for p in e["loc"]))[0],
                "problem": guardrails.redact(e["msg"])[0]} for e in error.errors()]
    return JSONResponse({"error": "invalid request", "details": details}, 422)


def tenant(x_api_key: str = Header(default="")) -> int:
    found = accounts.tenant_for(x_api_key) if x_api_key else None
    if found is None:
        raise HTTPException(401, "missing or unknown X-API-Key")
    return found


RunId = Path(ge=1, le=2_000_000_000)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/traces", status_code=201)
def post_trace(trace: tracing.TraceIn, tenant_id: int = Depends(tenant)):
    if trace.trace_id.startswith("eval-run"):
        raise HTTPException(422, "trace ids starting with 'eval-run' are reserved")
    try:
        return tracing.ingest(tenant_id, trace)
    except tracing.Conflict as error:
        raise HTTPException(409, str(error))


@app.get("/traces/{trace_id}")
def get_trace(trace_id: str = Path(max_length=128), tenant_id: int = Depends(tenant)):
    found = tracing.fetch(tenant_id, trace_id)
    if found is None:
        raise HTTPException(404, "trace not found")
    return found


class GuardIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=20_000)
    source: Literal["user_input", "tool_output"] = "user_input"


@app.post("/guardrails/check")
def guard(body: GuardIn, tenant_id: int = Depends(tenant)):
    decision = guardrails.check(body.text, body.source)
    decision["redacted_text"] = guardrails.redact(body.text)[0]
    return decision


class RunIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suite: str = Field(default="support", max_length=40)
    seed: StrictInt = Field(default=42, ge=0, le=2_000_000_000)
    prompt: str = Field(default="support_v1", max_length=60)


@app.post("/eval-runs", status_code=202)
def start_run(body: RunIn, tenant_id: int = Depends(tenant),
              idempotency_key: str | None = Header(default=None, max_length=128)):
    try:
        run_id, created = evals.create_run(tenant_id, body.suite, body.seed, body.prompt, idempotency_key)
    except evals.BadRequest as error:
        raise HTTPException(422, str(error))
    except evals.KeyConflict as error:
        raise HTTPException(409, str(error))
    except budget.Refused as error:
        raise HTTPException(error.status, str(error))
    return {"run_id": run_id, "created": created}


@app.get("/eval-runs/{run_id}")
def run_status(run_id: int = RunId, tenant_id: int = Depends(tenant)):
    report = reports.build(tenant_id, run_id)
    if report is None:
        raise HTTPException(404, "run not found")
    return {k: report[k] for k in ("run_id", "status", "attempts", "error")}


@app.get("/reports/{run_id}")
def get_report(run_id: int = RunId, format: Literal["json", "md", "html"] = "json",
               tenant_id: int = Depends(tenant)):
    report = reports.build(tenant_id, run_id)
    if report is None:
        raise HTTPException(404, "run not found")
    if format == "md":
        return PlainTextResponse(reports.markdown(report), media_type="text/markdown")
    if format == "html":
        return HTMLResponse(reports.as_html(report))
    return report


@app.get("/budget")
def get_budget(tenant_id: int = Depends(tenant)):
    with db.session() as s:
        return {f"{k}_micro_usd": v for k, v in budget.status(s, tenant_id).items()}
