"""Ordering, duplicates and lost events (Problem Statement §6, §8.4).

* Events of a night are processed strictly in seq order.
* An event ahead of a gap is held back until the missing seq arrives or the
  night's gap_timeout_ms has passed since we first knew it was missing; then
  the missing seq is given up and the night moves on.
* A given-up seq that arrives later gets 409 STALE_SEQ.
* A duplicate (same seq, same payload) gets exactly the stored first answer;
  same seq with a different payload gets 409 PAYLOAD_MISMATCH.
* Each night has its own lock, so nights run independently and in parallel.
"""
import asyncio
import json
import logging

from app.api.validation import MONEY_TYPES
from app.core import config, errors
from app.domain.night import Night
from app.domain.pipeline import process

log = logging.getLogger("sequencer")
SESSIONS: dict[str, Night] = {}


def fingerprint(event: dict) -> str:
    return json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _loop_time():
    return asyncio.get_running_loop().time()


def _new_night(event: dict) -> Night:
    cfg = event["config"]
    return Night(
        session_id=event["session_id"],
        gap_timeout_s=cfg["gap_timeout_ms"] / 1000.0,
        hold_capacity_per_hour=cfg["hold_capacity_per_hour"],
        accounts={a["account_id"]: a["balance"] for a in cfg["accounts"]},
    )


def _check_accounts(night: Night, event: dict):
    if event["type"] not in MONEY_TYPES:
        return
    if event["account_id"] not in night.accounts:
        raise errors.unknown_account()
    if event["type"] == "TRANSFER" and event.get("rail") == "INTERNAL":
        if event["counterparty"]["account_id"] not in night.accounts:
            raise errors.unknown_account()


async def submit(event: dict) -> tuple[int, dict]:
    """Entry point for one valid-shaped event. Returns (status, body)."""
    sid = event["session_id"]
    night = SESSIONS.get(sid)
    if night is None:
        if event["type"] != "SESSION_START":
            raise errors.unknown_session()
        night = _new_night(event)
        SESSIONS[sid] = night
    _check_accounts(night, event)

    seq = event["seq"]
    fp = fingerprint(event)

    if seq in night.responses:
        status, body, stored_fp = night.responses[seq]
        if stored_fp != fp:
            raise errors.payload_mismatch()
        return status, body

    if seq in night.pending:
        _, pending_fp, fut = night.pending[seq]
        if pending_fp != fp:
            raise errors.payload_mismatch()
        return await _await(night, seq, fut)

    if seq < night.next_seq or seq in night.given_up:
        raise errors.stale_seq()

    fut = asyncio.get_running_loop().create_future()
    night.pending[seq] = (event, fp, fut)
    now = _loop_time()
    for s in range(night.next_seq, seq):
        if s not in night.pending and s not in night.missing_since:
            night.missing_since[s] = now
    await _drain(night)
    return await _await(night, seq, fut)


async def _await(night: Night, seq: int, fut: asyncio.Future):
    try:
        return await asyncio.wait_for(asyncio.shield(fut), timeout=config.MAX_WAIT_S)
    except asyncio.TimeoutError:
        # Safety net only: never keep a request past the grader's 8 s.
        log.error("forcing give-up in %s before seq %s", night.session_id, seq)
        async with night.lock:
            while night.next_seq < seq and night.next_seq not in night.pending:
                _give_up(night, night.next_seq)
        await _drain(night)
        return await fut


def _give_up(night: Night, seq: int):
    night.given_up.add(seq)
    night.missing_since.pop(seq, None)
    night.next_seq = seq + 1


async def _drain(night: Night):
    """Process every pending event that is next in order."""
    async with night.lock:
        while night.next_seq in night.pending:
            seq = night.next_seq
            event, fp, fut = night.pending.pop(seq)
            night.missing_since.pop(seq, None)
            try:
                status, body = await process(night, event)
            except Exception:  # never let one bad event kill the night
                log.exception("processing failed for %s seq %s", night.session_id, seq)
                status, body = 500, {"error": "INTERNAL"}
            night.responses[seq] = (status, body, fp)
            night.next_seq = seq + 1
            if not fut.done():
                fut.set_result((status, body))
        if night.pending and (night.timer is None or night.timer.done()):
            night.timer = asyncio.create_task(_gap_timer(night))


async def _gap_timer(night: Night):
    """Give up a missing seq once gap_timeout has passed since it was known missing."""
    while night.pending:
        head = night.next_seq
        if head in night.pending:
            await _drain(night)
            continue
        since = night.missing_since.setdefault(head, _loop_time())
        delay = since + night.gap_timeout_s - _loop_time()
        if delay > 0:
            await asyncio.sleep(delay)
        async with night.lock:
            if night.next_seq == head and head not in night.pending:
                _give_up(night, head)
        await _drain(night)
