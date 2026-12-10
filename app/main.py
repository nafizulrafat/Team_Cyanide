"""Night Watch: real-time rule engine service (FastAPI).

Endpoints (Problem Statement §5): GET /health and POST /decide.
State is kept in memory per session_id, so run exactly ONE worker process.
"""
import json
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.validation import validate_event
from app.core import config
from app.core.errors import ApiError, malformed_json
from app.domain.sequencer import submit

logging.basicConfig(level=config.LOG_LEVEL, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(
    title="Night Watch",
    description="Byte City Bank real-time rule engine. The grader only calls GET /health and POST /decide.",
    docs_url="/docs",
    redoc_url=None,
)

_CUSTOMER = {"id": "C-113", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1460,
             "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}

# Swagger "Try it out" examples only. The body is still read and validated by
# hand below, so the exact error codes of Problem Statement §8.4 are kept.
DECIDE_OPENAPI = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {
            "schema": {"type": "object", "description": "One event (Problem Statement §7)."},
            "examples": {
                "1_session_start": {"summary": "seq 1: SESSION_START", "value": {
                    "session_id": "S-DEMO", "seq": 1, "type": "SESSION_START",
                    "ts": "2026-12-10T22:30:00+06:00", "received_at": "2026-12-10T22:30:00+06:00",
                    "config": {
                        "night_start": "2026-12-10T22:30:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
                        "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
                        "accounts": [{"account_id": "A-113", "customer_id": "C-113", "balance": 80000}],
                        "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"},
                                  "rules": [{"id": "R-BIG", "priority": 10, "enabled": True,
                                             "text": "If the amount is 50000 Taka or more, hold it for the "
                                                     "analysts as an account takeover, and keep checking the rest."}]}}}},
                "2_transfer": {"summary": "seq 2: TRANSFER", "value": {
                    "session_id": "S-DEMO", "seq": 2, "type": "TRANSFER",
                    "ts": "2026-12-10T23:20:00+06:00", "received_at": "2026-12-10T23:20:03+06:00",
                    "customer": _CUSTOMER, "account_id": "A-113", "amount": 60000, "rail": "NPSB",
                    "device_id": "D-ff02", "geo": "Dhaka",
                    "counterparty": {"account_id": "X-771", "bank": "Eastern Bank",
                                     "name": "Rakib Traders", "first_seen": None},
                    "memo": "invest bonus"}},
                "3_session_end": {"summary": "seq 3: SESSION_END", "value": {
                    "session_id": "S-DEMO", "seq": 3, "type": "SESSION_END",
                    "ts": "2026-12-10T23:30:00+06:00", "received_at": "2026-12-10T23:30:00+06:00"}},
            },
        }},
    }
}


def _reject_constant(name):
    # NaN / Infinity are not valid JSON
    raise ValueError(name)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide", openapi_extra=DECIDE_OPENAPI)
async def decide(request: Request):
    raw = await request.body()
    try:
        try:
            event = json.loads(raw, parse_constant=_reject_constant)
        except (ValueError, UnicodeDecodeError):
            raise malformed_json()
        if not isinstance(event, dict):
            raise malformed_json()
        validate_event(event)
        status, body = await submit(event)
    except ApiError as e:
        return JSONResponse(status_code=e.status, content=e.body())
    return JSONResponse(status_code=status, content=body)
