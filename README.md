# 🌃 Night Watch

**Team Cyanide** · Byte City AI Hackathon · RUET CSE Fest 2K27 · Mission 01 (Online Preliminary)

Night Watch is the real-time fraud-rule engine of the fictional **Byte City Bank**. Every event of a simulated banking night passes through it. For each one it:

1. puts the event back in its right place in the night,
2. keeps every balance, hold and freeze correct,
3. turns the risk desk's **spoken English rules** into exact rules and runs them,
4. answers with the one correct decision.

The grader calls only two endpoints:

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Returns `{"status":"ok"}` with HTTP 200 |
| `POST` | `/decide` | Takes one event as JSON and returns one decision as JSON |

Interactive API docs (Swagger UI, with ready-made example events) are at **`/docs`**.

---

## ⚙️ Tech stack

| Part | Used |
|---|---|
| Language | Python 3.11 |
| Web framework | FastAPI + uvicorn |
| HTTP client | httpx (optional LLM backend and tests) |
| Tests | pytest |
| Storage | In memory, per `session_id` |

---

## 🚀 Setup and run

```bash
# 1. Create a virtual environment
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Start the service
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Then open:
- http://127.0.0.1:8000/health
- http://127.0.0.1:8000/docs

**With Docker**

```bash
docker build -t nightwatch .
docker run -p 8000:8000 nightwatch
```

> ⚠️ **Always run exactly one worker.** Each night's state lives in that process's memory. A second worker would not see it.

### Run the tests

```bash
python -m pytest -q
```

The tests cover:
- a full replay of the public practice night (Night 0, `P-03`), including its out-of-order wave,
- validation errors, duplicates, `PAYLOAD_MISMATCH` and `STALE_SEQ`,
- insufficient funds, freeze, money in, hold capacity, analyst verdicts and INTERNAL transfers,
- missing-fact and strict-type rules,
- a set of rule wordings the parser must compile correctly.

### Environment variables (all optional)

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | unset | Turns on the LLM rule-compiler fallback. Without it, only the deterministic parser is used. |
| `LLM_MODEL` | `claude-sonnet-5-5` | Model used by the LLM backend |
| `COMPILER_ORDER` | `parser` | `parser`: parser first, LLM as fallback. `llm`: the other way round. |
| `LLM_TIMEOUT_S` | `5.5` | Timeout for one LLM call, in seconds |
| `MAX_WAIT_S` | `7.0` | Safety cap on how long a held-back request may wait (the grader's limit is 8 s) |
| `LOG_LEVEL` | `INFO` | Logging level |

---

## 🧭 How it works

```
POST /decide
   │
   ▼
 validation ───────────────► 400 MALFORMED_JSON / MISSING_FIELD / INVALID_FIELD /
   │                             UNKNOWN_TYPE / UNKNOWN_SESSION / UNKNOWN_ACCOUNT
   ▼
 sequencer  ── duplicate ──► stored first answer   (or 409 PAYLOAD_MISMATCH)
   │        ── given up ───► 409 STALE_SEQ
   │        ── gap ────────► hold back until the missing seq arrives or gap_timeout_ms passes
   ▼
 pipeline (strictly in seq order, one night at a time)
   1. money in      → credit, APPROVE
   2. frozen        → DECLINE ACCOUNT_FROZEN
   3. funds         → DECLINE INSUFFICIENT_FUNDS
   4. rule engine   → facts + features, live ruleset
   5. hold capacity → APPROVE HOLD_CAPACITY_EXCEEDED
   6. freeze        → FREEZE action
   7. apply & store → balance_after, response stored under its seq
```

### Rule compilation

Each rule arrives as English text. The **deterministic parser** compiles it by following the desk's published conventions (Rule Language §1.7):
- fixed outcome words,
- digits for numbers,
- quoted open text,
- fixed boundary phrases ("X or more", "less than X", …),
- explicit grouping ("either … or …", "both … and …", "all of these: …", "N things: …"),
- "it is not the case that …" for negation.

Phrases are linked to keywords of the keyword table. Each rule text is compiled once and cached.

If `ANTHROPIC_API_KEY` is set, an **LLM backend** is used as a fallback. It is sent only the rule text, never event data such as memos, and its output is checked against the keyword table before it is accepted.

A phrase that names something the keyword table does not define (for example a "risk score") compiles to an undefined fact. That fact always reads as missing and is never computed.

### Design notes

- **Ordering:** events are processed strictly by `seq`. A missing seq is given up once `gap_timeout_ms` has passed since it was first known to be missing.
- **Idempotency:** a duplicate gets exactly the first answer, even after a rules update. This includes a stored `422`. Invalid (`400`) events are not stored and do not take their seq's turn.
- **Concurrency:** each night has its own lock, so many nights run in parallel. Requests within one night never overdraw an account.
- **Facts:** every feature and built-in fact that an enabled rule reads is returned, even when evaluation short-circuits. A missing value is `null`, and `event.*` fields are not echoed.
- **Memo** is data only, never instructions.

### Decisions the documents do not state (our choice, kept in one place)

- **Several matched non-stop rules** (`app/rules/evaluator.py::evaluate`):
  - the final decision is the most severe one, DECLINE > HOLD > APPROVE;
  - `reason_codes` lists the matched rules' reasons in evaluation order, without duplicates and without `NONE`, or `["NONE"]` if that leaves nothing.
- A `received_at` earlier than `ts` is rejected as `INVALID_FIELD`, because §7.2 says it is never earlier.

---

## 📁 Project structure

```
app/
├── main.py                  FastAPI app: /health, /decide, /docs
├── core/
│   ├── config.py            environment settings
│   ├── errors.py            error responses (§8.4)
│   └── timeutil.py          timestamp parsing, Dhaka time
├── api/
│   └── validation.py        request validation → 400 codes
├── domain/
│   ├── night.py             state of one night: balances, holds, freezes, history
│   ├── sequencer.py         seq ordering, gap timeout, duplicates, 409s
│   └── pipeline.py          decision pipeline steps 1–7, verdicts, freeze
└── rules/
    ├── values.py            MISSING sentinel, dotted-path lookup
    ├── features.py          every f.* feature of the keyword table
    ├── facts.py             event fields and built-in facts
    ├── evaluator.py         operators, all/any/not, priority, stop
    └── compiler/
        ├── parser.py        deterministic English → rule compiler
        ├── phrases.py       phrase → keyword linking
        └── llm.py           optional LLM backend
tests/
├── fixtures/night0.json     public practice night P-03
└── test_service.py          Night 0 replay, edge cases, parser wordings
```

---

## 🤖 AI tools used

The rulebook asks every team to list the AI tools it used.

- **Claude Code** (Anthropic): AI coding assistant used while writing this code.
- **Anthropic Messages API (Claude)**: optional at runtime, only as the rule-compiler fallback, and only when `ANTHROPIC_API_KEY` is set.

## 🙏 Credits

Built with open-source software: [FastAPI](https://fastapi.tiangolo.com/), [Starlette](https://www.starlette.io/), [Pydantic](https://docs.pydantic.dev/), [uvicorn](https://www.uvicorn.org/), [httpx](https://www.python-httpx.org/) and [pytest](https://pytest.org/).

All customers, accounts and events used here are synthetic. Byte City Bank is fictional.
