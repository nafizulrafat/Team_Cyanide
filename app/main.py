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

app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None)


def _reject_constant(name):
    # NaN / Infinity are not valid JSON
    raise ValueError(name)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/decide")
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
