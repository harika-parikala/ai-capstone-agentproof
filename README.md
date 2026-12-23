# AgentProof

Eval, guardrail and cost gateway for AI agents: trace every run, grade it against a golden set,
block attacks, cap spend, and fail CI when quality or cost regresses. Costs $0 to run.

```
Agent under test --(trace)--> POST /traces --> dedupe --> redact PII --> traces + spans
                                                                             |
POST /eval-runs --> budget check (402/429) --> queue --> worker (3 tries, alert)
                                                          |-> agent --> guardrails
                                                          |-> graders + judge --> results
GET /reports/{id} <-- pass rate, cost, latency p50/p95, ASR, FPR, calibration
CLI + GitHub Action --> compare with baseline --> exit 0 / exit 1 + Markdown diff
```

## Run it
```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m agentproof.cli seed                          # demo tenant, API key "demo-key"
python -m uvicorn agentproof.api:app --port 8000       # API docs at http://localhost:8000/docs
```
With Docker and Postgres instead: `docker compose up --build`.

```bash
curl -X POST localhost:8000/eval-runs -H "X-API-Key: demo-key" -H "Content-Type: application/json" -d '{}'
curl "localhost:8000/reports/1?format=md" -H "X-API-Key: demo-key"
```

## Commands
| Command | Does |
|---|---|
| `agentproof run --suite support --baseline main` | Regression gate (exit 0 pass, 1 fail, 2 error) |
| `agentproof baseline` | Rewrite the baseline after an intended change |
| `agentproof label` then `agentproof calibrate` | Hand-label 30 replies, get agreement and kappa |
| `python -m agentproof.cli budget [--limit-micro N]` | Show or set the demo tenant's budget |
| `python scripts/add_test_proof.py` | Copy real test output into EVIDENCE.md |
| `pytest -q` | Tests (set `TEST_DATABASE_URL` to use an empty Postgres database) |

## Rules
- **Money:** integer micro-dollars. Cached input is part of input; reasoning tokens are billed as
  output; each LLM span rounds up once.
- **Budget:** allowed when `spent + reserved + estimate <= limit` (UTC month). Traces sent by
  clients are always accepted, because that money is already spent.
- **Limits:** 2 active runs and 10 runs per minute per tenant (429).
- **Retries:** same `trace_id` + same body returns the first response; different body is 409.
  `POST /eval-runs` also accepts an `Idempotency-Key` header.

## Indexes
| Index | Why |
|---|---|
| unique (tenant_id, trace_id) | idempotency and trace lookup |
| (tenant_id, created_at) on traces | monthly spend |
| unique (trace_pk, seq) | read a trace's spans in order |
| (tenant_id, created_at), (status) on eval_runs | limits, job queue |
| unique (run_id, case_id) | one result per case |

## Honest limitations
- **The agent and model are simulated.** It reacts only to certain instructions in the prompt, so
  the gate demo shows the mechanism, not real LLM behaviour. Tokens, latency and cost are simulated.
- **The 100% pass rate is expected**: the golden set was written alongside this agent.
- **The mock judge is a keyword heuristic.** It agreed with one human on 30 simple simulated replies
  (100% after one label was changed; 96.7% before). That says nothing about a real AI judge. It always
  gives the same verdict and grades one reply at a time, so there is no position-swap test.
- **ASR/FPR are not independent evidence.** The detectors and the red-team set have the same author.
  Some attacks still succeed (paraphrases) and one harmless message is blocked.
- Guardrails cover English and some Telugu-English phrases. PII detection is pattern based: no
  names or addresses, and only Indian-style phone numbers.
- The budget estimate is exact only because the agent is simulated.
- One worker process is assumed. No UI, login system or TLS. The demo key is for local use only.
- The Ollama judge path and the Docker setup have not been run by the builder.
- A pull request can edit `config/gate.yaml`; protect that file with code review.

## Extras beyond the brief
`Idempotency-Key` on eval runs, a `label` helper, a gate on ASR/FPR as well as quality and cost,
`GET /budget`, and HTML reports.
