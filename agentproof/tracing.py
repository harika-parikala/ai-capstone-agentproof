"""Idempotent trace ingestion."""
import hashlib
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from . import db, guardrails, pricing

Tokens = Field(default=0, ge=0, le=10_000_000)
UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def holds_pii(identifier: str) -> bool:
    """IDs are stored and logged as they are, so personal data in them is refused."""
    bare = UUID.sub(" ", identifier)
    return any(guardrails.redact(text)[1] for text in (bare, re.sub(r"[_.:-]", " ", bare)))


class SpanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["llm", "tool", "guardrail"]
    name: str = Field(min_length=1, max_length=80)
    model: str | None = Field(default=None, max_length=80)
    status: Literal["ok", "error", "blocked"] = "ok"
    input_tokens: StrictInt = Tokens
    cached_input_tokens: StrictInt = Tokens
    output_tokens: StrictInt = Tokens
    reasoning_tokens: StrictInt = Tokens
    latency_ms: StrictInt = Field(default=0, ge=0, le=3_600_000)
    input_text: str = Field(default="", max_length=20_000)
    output_text: str = Field(default="", max_length=20_000)

    @model_validator(mode="after")
    def _priced(self):
        if self.kind == "llm":
            if not self.model:
                raise ValueError("llm spans need a model")
            self.cost()  # raises on unknown model or bad cached count
        return self

    def cost(self) -> int:
        if self.kind != "llm":
            return 0
        return pricing.span_cost_micro(self.model, self.input_tokens, self.cached_input_tokens,
                                       self.output_tokens, self.reasoning_tokens)


class TraceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trace_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    agent: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,80}$")
    spans: list[SpanIn] = Field(min_length=1, max_length=100)

    @field_validator("trace_id", "agent")
    @classmethod
    def _no_pii(cls, value: str) -> str:
        if holds_pii(value):
            raise ValueError("must not contain personal data or secrets")
        return value


class Conflict(Exception):
    pass


def payload_hash(trace: TraceIn) -> str:
    canonical = json.dumps(trace.model_dump(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8", "surrogatepass")).hexdigest()


def _existing(tenant_id: int, trace_id: str):
    with db.session() as s:
        return s.scalar(select(db.Trace).where(db.Trace.tenant_id == tenant_id,
                                               db.Trace.trace_id == trace_id))


def _replay(row, digest: str) -> dict:
    if row.payload_hash != digest:
        raise Conflict(f"trace_id '{row.trace_id}' already exists with a different payload")
    return row.response


def _agent_id(tenant_id: int, name: str) -> int:
    query = select(db.Agent.id).where(db.Agent.tenant_id == tenant_id, db.Agent.name == name)
    with db.session() as s:
        found = s.scalar(query)
    if found:
        return found
    try:
        with db.session() as s:
            agent = db.Agent(tenant_id=tenant_id, name=name)
            s.add(agent)
            s.flush()
            return agent.id
    except IntegrityError:  # another request created it first
        with db.session() as s:
            return s.scalar(query)


def ingest(tenant_id: int, trace: TraceIn) -> dict:
    digest = payload_hash(trace)
    if (row := _existing(tenant_id, trace.trace_id)) is not None:
        return _replay(row, digest)

    spans, decisions, total = [], [], 0
    for seq, span in enumerate(trace.spans):
        for field, source in (("input_text", "tool_output" if span.kind == "tool" else "user_input"),
                              ("output_text", "tool_output" if span.kind == "tool" else "agent_output")):
            # the tool's own arguments are not screened as tool output
            if span.kind == "tool" and field == "input_text":
                continue
            decision = guardrails.check(getattr(span, field), source)
            if decision["action"] != "allow":
                decisions.append({"span": seq, **decision})
        cost = span.cost()
        total += cost
        data = span.model_dump()
        data["input_text"] = guardrails.redact(span.input_text)[0]
        data["output_text"] = guardrails.redact(span.output_text)[0]
        data["name"] = guardrails.redact(span.name)[0]
        if span.model:
            data["model"] = guardrails.redact(span.model)[0]
        spans.append(dict(seq=seq, cost_micro=cost, **data))

    response = {"trace_id": trace.trace_id, "spans": len(spans), "cost_micro_usd": total,
                "policy_decisions": decisions}
    agent_id = _agent_id(tenant_id, trace.agent)
    try:
        with db.session() as s:
            row = db.Trace(tenant_id=tenant_id, agent_id=agent_id, trace_id=trace.trace_id,
                           payload_hash=digest, cost_micro=total, response=response)
            s.add(row)
            s.flush()
            s.add_all(db.Span(trace_pk=row.id, **data) for data in spans)
    except IntegrityError:  # concurrent retry won the race
        if (row := _existing(tenant_id, trace.trace_id)) is None:
            raise
        return _replay(row, digest)
    return response


def fetch(tenant_id: int, trace_id: str) -> dict | None:
    row = _existing(tenant_id, trace_id)
    if row is None:
        return None
    with db.session() as s:
        spans = s.scalars(select(db.Span).where(db.Span.trace_pk == row.id).order_by(db.Span.seq)).all()
        columns = [c.name for c in db.Span.__table__.columns if c.name not in ("id", "trace_pk")]
        return {"trace_id": row.trace_id, "cost_micro_usd": row.cost_micro,
                "spans": [{c: getattr(sp, c) for c in columns} for sp in spans]}
