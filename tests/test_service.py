"""Tests: Night 0 replay (public test case) plus hand-made edge cases.

Run: python -m pytest -q
"""
import asyncio
import copy
import json
from pathlib import Path

import httpx
import pytest

from app.domain import sequencer
from app.main import app

FIXTURE = Path(__file__).parent / "fixtures" / "night0.json"
CUSTOMER = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 100,
            "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Dhaka"}


def client():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _fresh_sessions():
    sequencer.SESSIONS.clear()
    yield
    sequencer.SESSIONS.clear()


def strip(body):
    body = dict(body)
    body.pop("explanation", None)
    return body


# ------------------------------------------------------------------ Night 0
def test_night0_replay():
    night = json.loads(FIXTURE.read_text(encoding="utf-8"))
    deliveries = night["deliveries"]
    by_seq = {d["event"]["seq"]: d for d in deliveries}

    async def go():
        results = {}
        async with client() as c:
            async def send(seq, delay=0.0):
                await asyncio.sleep(delay)
                r = await c.post("/decide", json=by_seq[seq]["event"])
                results[seq] = r

            await send(1)
            await send(2)
            # out-of-order wave: 4 then 3, 50 ms apart
            await asyncio.gather(send(4), send(3, 0.05))
            for s in (5, 6, 7):
                await send(s)
        return results

    results = run(go())
    for seq, d in by_seq.items():
        r = results[seq]
        assert r.status_code == d["status"], seq
        assert strip(r.json()) == strip(d["body"]), (seq, r.json())


# ------------------------------------------------------------------ helpers
def start_event(sid="S-T", rules=None, balance=100000, capacity=5, accounts=None):
    return {
        "session_id": sid, "seq": 1, "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": capacity, "gap_timeout_ms": 1500,
            "accounts": accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": balance}],
            "rules": rules or {"version": "R", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }


def transfer(seq, amount, minute, sid="S-T", rail="NPSB", cp="X-9", first_seen=None):
    ts = f"2026-12-10T22:{minute:02d}:00+06:00"
    return {
        "session_id": sid, "seq": seq, "type": "TRANSFER", "ts": ts, "received_at": ts,
        "customer": CUSTOMER, "account_id": "A-1", "amount": amount, "rail": rail,
        "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {"account_id": cp, "bank": "B", "name": "N", "first_seen": first_seen},
    }


def ruleset(*rules, default=("APPROVE", "NONE")):
    return {"version": "T", "default": {"decision": default[0], "reason": default[1]},
            "rules": [{"id": rid, "priority": p, "enabled": True, "text": t} for rid, p, t in rules]}


async def post(c, ev):
    r = await c.post("/decide", json=ev)
    return r.status_code, r.json()


# ------------------------------------------------------------------ validation
def test_validation_errors():
    async def go():
        async with client() as c:
            r = await c.post("/decide", content=b"{not json")
            assert (r.status_code, r.json()) == (400, {"error": "MALFORMED_JSON"})
            r = await c.post("/decide", content=b"[1,2]")
            assert r.json() == {"error": "MALFORMED_JSON"}
            assert await post(c, transfer(2, 10, 1, sid="NOPE")) == (400, {"error": "UNKNOWN_SESSION"})
            assert (await post(c, start_event()))[0] == 200
            ev = transfer(2, 10, 1); del ev["amount"]
            assert await post(c, ev) == (400, {"error": "MISSING_FIELD"})
            ev = transfer(2, -5, 1)
            assert await post(c, ev) == (400, {"error": "INVALID_FIELD"})
            ev = transfer(2, 10, 1, rail="SWIFT")
            assert await post(c, ev) == (400, {"error": "INVALID_FIELD"})
            ev = transfer(2, 10, 1); ev["type"] = "WIRE"
            assert await post(c, ev) == (400, {"error": "UNKNOWN_TYPE"})
            ev = transfer(2, 10, 1); ev["account_id"] = "A-404"
            assert await post(c, ev) == (400, {"error": "UNKNOWN_ACCOUNT"})
            ev = transfer(2, 10, 1, rail="INTERNAL", cp="A-404")
            assert await post(c, ev) == (400, {"error": "UNKNOWN_ACCOUNT"})
            ev = transfer(2, 10, 1); ev["ts"] = "2026-12-10 22:01:00"
            assert await post(c, ev) == (400, {"error": "INVALID_FIELD"})
            ev = transfer(2, 10, 1); ev["memo"] = None   # memo may be null
            assert (await post(c, ev))[0] == 200
    run(go())


# ------------------------------------------------------------------ idempotency & ordering
def test_duplicate_and_mismatch_and_stale():
    async def go():
        async with client() as c:
            await post(c, start_event())
            s1, b1 = await post(c, transfer(2, 1000, 1))
            assert s1 == 200 and b1["balance_after"] == 99000
            # duplicate: identical answer, no second debit
            assert await post(c, transfer(2, 1000, 1)) == (s1, b1)
            # same seq, different payload
            assert await post(c, transfer(2, 2000, 1)) == (409, {"error": "PAYLOAD_MISMATCH"})
            # seq 3 lost: seq 4 waits for the gap timeout, then goes on
            s4, b4 = await post(c, transfer(4, 500, 3))
            assert s4 == 200 and b4["balance_after"] == 98500
            # late copy of the given-up seq 3
            assert await post(c, transfer(3, 100, 2)) == (409, {"error": "STALE_SEQ"})
    run(go())


# ------------------------------------------------------------------ bank mechanics
def test_insufficient_freeze_and_money_in():
    rules = ruleset(("R1", 1, "If the amount is 5000 Taka or more, decline it as mule activity, "
                               "freeze the account, and don't check any further rules."))
    async def go():
        async with client() as c:
            await post(c, start_event(rules=rules, balance=3000))
            s, b = await post(c, transfer(2, 4000, 1))
            assert (b["decision"], b["reason_codes"], b["balance_after"]) == ("DECLINE", ["INSUFFICIENT_FUNDS"], 3000)
            credit = {"session_id": "S-T", "seq": 3, "type": "SALARY_CREDIT",
                      "ts": "2026-12-10T22:02:00+06:00", "received_at": "2026-12-10T22:02:00+06:00",
                      "customer": CUSTOMER, "account_id": "A-1", "amount": 10000, "source": "ACME"}
            s, b = await post(c, credit)
            assert (b["decision"], b["balance_after"]) == ("APPROVE", 13000)
            s, b = await post(c, transfer(4, 6000, 3))
            assert b["decision"] == "DECLINE" and b["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
            assert b["matched_rules"] == ["R1"] and b["reason_codes"] == ["MULE_ACTIVITY"]
            s, b = await post(c, transfer(5, 10, 4))
            assert (b["decision"], b["reason_codes"]) == ("DECLINE", ["ACCOUNT_FROZEN"])
            credit2 = dict(credit, seq=6, ts="2026-12-10T22:05:00+06:00", received_at="2026-12-10T22:05:00+06:00")
            s, b = await post(c, credit2)
            assert b["balance_after"] == 23000  # credited even when frozen
    run(go())


def test_hold_capacity_and_verdicts():
    rules = ruleset(("H", 1, "If the amount is 100 Taka or more, hold it for the analysts as mule activity "
                              "and keep checking the rest."))
    async def go():
        async with client() as c:
            await post(c, start_event(rules=rules, capacity=1, balance=10000))
            s, b = await post(c, transfer(2, 1000, 1, cp="X-BAD"))
            assert (b["decision"], b["balance_after"]) == ("HOLD", 9000)
            s, b = await post(c, transfer(3, 1000, 2))
            assert (b["decision"], b["reason_codes"], b["matched_rules"]) == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["H"])
            assert b["balance_after"] == 8000
            verdict = {"session_id": "S-T", "seq": 4, "type": "ANALYST_VERDICT",
                       "ts": "2026-12-10T22:03:00+06:00", "received_at": "2026-12-10T22:03:00+06:00",
                       "ref_seq": 2, "verdict": "FRAUD"}
            assert (await post(c, verdict))[1]["decision"] == "ACK"
            night = sequencer.SESSIONS["S-T"]
            assert night.accounts["A-1"] == 9000          # released
            assert "X-BAD" in night.fraud_payees
    run(go())


def test_internal_transfer_credits_receiver():
    accounts = [{"account_id": "A-1", "customer_id": "C-1", "balance": 5000},
                {"account_id": "A-2", "customer_id": "C-2", "balance": 0}]
    async def go():
        async with client() as c:
            await post(c, start_event(accounts=accounts))
            s, b = await post(c, transfer(2, 2000, 1, rail="INTERNAL", cp="A-2"))
            assert b["decision"] == "APPROVE"
            assert sequencer.SESSIONS["S-T"].accounts == {"A-1": 3000, "A-2": 2000}
    run(go())


def test_compilation_failed_keeps_default():
    rules = ruleset(("BAD", 1, "Something nobody can parse at all."))
    async def go():
        async with client() as c:
            s, b = await post(c, start_event(rules=rules))
            assert (s, b) == (422, {"error": "COMPILATION_FAILED"})
            assert await post(c, start_event(rules=rules)) == (422, {"error": "COMPILATION_FAILED"})
            s, b = await post(c, transfer(2, 100, 1))
            assert (b["decision"], b["reason_codes"]) == ("APPROVE", ["NONE"])
    run(go())


# ------------------------------------------------------------------ evaluator semantics
def test_missing_and_type_rules():
    from app.rules.evaluator import eval_leaf
    from app.rules.values import MISSING
    assert eval_leaf(MISSING, "neq", "x") is False
    assert eval_leaf(MISSING, "not_in", ["x"]) is False
    assert eval_leaf(MISSING, "is_missing", None) is True
    assert eval_leaf(True, "eq", 1) is False
    assert eval_leaf(1, "eq", True) is False
    assert eval_leaf("7000", "eq", 7000) is False
    assert eval_leaf("Hello WORLD", "contains_any", ["world"]) is True
    assert eval_leaf("abc", "contains_any", [""]) is True
    assert eval_leaf("abc", "contains_any", []) is False
    assert eval_leaf("x", "in", []) is False
    assert eval_leaf("x", "not_in", []) is True
    assert eval_leaf(True, "gt", 0) is False


# ------------------------------------------------------------------ parser wordings
PARSER_CASES = [
    ("If the customer is elderly and the amount is at least 20000 Taka, hold it as a social engineering scam and keep checking the rest.",
     {"all": [{"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"},
              {"fact": "event.amount", "op": "gte", "value": 20000}]}),
    ("If the card payment is made online and the merchant's country is none of these: \"BD\", hold it as card testing and keep checking the rest.",
     {"all": [{"fact": "event.entry_mode", "op": "eq", "value": "ONLINE"},
              {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]}]}),
    ("If either both the amount is more than 50000 Taka and the transfer is sent by RTGS or the payee is new, hold it as mule activity and keep checking the rest.",
     {"any": [{"all": [{"fact": "event.amount", "op": "gt", "value": 50000},
                       {"fact": "event.rail", "op": "eq", "value": "RTGS"}]},
              {"fact": "counterparty.is_new", "op": "eq", "value": True}]}),
    ("If the number of different accounts that sent transfers to the same payee account in the 15 minutes before this one, counting this one, is 3 or more, decline it as mule activity and don't check any further rules.",
     {"fact": "f.senders_15m", "op": "gte", "value": 3}),
    ("If the whether the payee is new equals the number 1, decline it as mule activity and keep checking the rest.",
     {"fact": "counterparty.is_new", "op": "eq", "value": 1}),
    ("If the amount as a whole percent of the customer's average monthly outgoing amount is 300 or more, hold it as a social engineering scam and keep checking the rest.",
     {"fact": "txn.amount_pct_of_monthly_avg", "op": "gte", "value": 300}),
    ("If the customer's risk score is more than 80, decline it as an account takeover and don't check any further rules.",
     {"fact": "__undefined__", "op": "gt", "value": 80}),
]


@pytest.mark.parametrize("text,expected", PARSER_CASES)
def test_parser_wordings(text, expected):
    from app.rules.compiler.parser import parse_rule_text
    assert parse_rule_text(text)["when"] == expected
