# Night Watch — Team Cyanide

Byte City AI Hackathon (RUET CSE Fest 2K27), Mission 01. Night Watch is a real-time fraud-rule engine for the fictional Byte City Bank. It exposes `GET /health` and `POST /decide` as the problem statement specifies.

## Tech stack

- Python 3.11, FastAPI, uvicorn (one worker; the state lives in memory)
- httpx (only for the optional LLM backend and for tests)
- pytest

## Setup and run

```bash
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
python -m pytest -q             # tests
```

Docker: `docker build -t nightwatch . && docker run -p 8000:8000 nightwatch`

**Always use exactly one worker.** Every night's state is held in that process's memory.

### Environment variables (all optional)

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | unset | Turns on the LLM rule-compiler fallback. Without it, only the deterministic parser is used. |
| `LLM_MODEL` | `claude-sonnet-5-5` | The model the LLM backend calls |
| `COMPILER_ORDER` | `parser` | `parser` runs the parser first and the LLM as fallback; `llm` reverses that |
| `LLM_TIMEOUT_S` | `5.5` | Timeout for one LLM call |
| `MAX_WAIT_S` | `7.0` | Safety cap on how long a held-back request can wait (grader limit is 8 s) |

## Structure

```
app/
  main.py                  FastAPI app: /health, /decide
  core/                    config, error codes, timestamp helpers
  api/validation.py        request validation -> 400 error codes
  domain/
    night.py               state of one night (balances, holds, freezes, history)
    sequencer.py           seq ordering, gap timeout, duplicates, STALE_SEQ / PAYLOAD_MISMATCH
    pipeline.py            decision pipeline steps 1-7, holds, verdicts, freeze
  rules/
    values.py              MISSING sentinel, dotted-path lookup
    features.py            every f.* feature of the keyword table
    facts.py               event fields + built-in facts
    evaluator.py           operators, all/any/not, priority order, stop, combination
    compiler/
      parser.py            deterministic English -> rule compiler (convention based)
      phrases.py           phrase -> keyword linking
      llm.py               optional LLM backend (rule text only, validated output)
tests/
  fixtures/night0.json     public practice night P-03
  test_service.py          Night 0 replay + edge cases
```

## Design notes

- **Ordering:** events are processed strictly in `seq` order. A gap is waited for until `gap_timeout_ms` has passed since the missing seq was first known to be missing; then that seq is given up. A late copy of a given-up seq gets `409 STALE_SEQ`.
- **Idempotency:** a duplicate (same seq, same full payload) gets the stored first answer, including a stored 422. The same seq with a different payload gets `409 PAYLOAD_MISMATCH`. Invalid (400) events are not stored.
- **Facts:** every feature and built-in fact read by an enabled rule is computed for every event that reaches the rule engine, independent of short-circuiting. A missing value is `null`, and `event.*` fields are not echoed.
- **Rule compilation:** each rule text is compiled once and cached. A phrase with no keyword compiles to an undefined fact, which always reads as missing; it is never computed. A disabled rule that fails to compile is skipped, because it cannot change any answer.
- **Memo** is treated only as data and is never sent to any model.
- **Not specified in the documents (our choice, in one place):** how several matched non-stop rules combine. `app/rules/evaluator.py::evaluate` uses the most severe decision (DECLINE > HOLD > APPROVE). `reason_codes` lists the matched rules' reasons in evaluation order, without duplicates and without `NONE`, and is `["NONE"]` if that leaves nothing.
- `received_at` earlier than `ts` is rejected as `INVALID_FIELD`, because §7.2 says it is never earlier.

## AI tools used

- **Claude Code** (Anthropic), the AI coding assistant, helped write this code.
- Optional at runtime: Anthropic Messages API (Claude), used only if `ANTHROPIC_API_KEY` is set.

## Credits

FastAPI, Starlette, Pydantic, uvicorn, httpx, pytest (all open source).
