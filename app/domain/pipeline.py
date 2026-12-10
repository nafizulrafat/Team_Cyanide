"""Processing of one event, in seq order (Problem Statement §8, §10)."""
from app.api.validation import MONEY_IN_TYPES, MONEY_OUT_TYPES
from app.core.errors import COMPILATION_FAILED_BODY, COMPILATION_FAILED_STATUS
from app.core.timeutil import dhaka, epoch, parse_ts
from app.domain.night import Hold, Night
from app.rules.compiler import CompilationFailed, compile_ruleset, empty_ruleset
from app.rules.evaluator import evaluate
from app.rules.facts import FactContext

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def ack():
    return 200, {k: (list(v) if isinstance(v, list) else v) for k, v in ACK.items()}


async def process(night: Night, event: dict) -> tuple[int, dict]:
    etype = event["type"]
    ts_dt = parse_ts(event["ts"])
    t = epoch(ts_dt)

    if etype == "SESSION_START":
        result = await _session_start(night, event)
    elif etype == "RULES_UPDATE":
        result = await _rules_update(night, event)
    elif etype in MONEY_IN_TYPES:
        result = _money_in(night, event)
    elif etype in MONEY_OUT_TYPES:
        result = _money_out(night, event, ts_dt, t)
    elif etype == "ANALYST_VERDICT":
        _verdict(night, event)
        result = ack()
    else:
        if etype == "BENEFICIARY_ADD":
            key = (event["customer"]["id"], event["beneficiary"]["account_id"])
            night.beneficiary_adds[key] = t
        result = ack()

    # history: every valid, non-duplicate event processed, whatever decision it got
    night.history.append((event, t))
    night.processed[event["seq"]] = event
    return result


# ---------------------------------------------------------------- rulesets
async def _session_start(night: Night, event: dict):
    rules = event["config"]["rules"]
    try:
        night.ruleset = await compile_ruleset(rules)
    except CompilationFailed:
        night.ruleset = empty_ruleset(rules)  # no rules, only the default (§1.8)
        return COMPILATION_FAILED_STATUS, dict(COMPILATION_FAILED_BODY)
    return ack()


async def _rules_update(night: Night, event: dict):
    try:
        night.ruleset = await compile_ruleset(event["rules"])
    except CompilationFailed:
        return COMPILATION_FAILED_STATUS, dict(COMPILATION_FAILED_BODY)  # previous ruleset stays
    return ack()


# ---------------------------------------------------------------- money
def _money_body(decision, reasons, matched, actions, balance, facts, explanation):
    return {
        "decision": decision,
        "reason_codes": reasons,
        "matched_rules": matched,
        "actions": actions,
        "balance_after": balance,
        "facts": facts,
        "explanation": explanation,
    }


def _money_in(night: Night, event: dict):
    acc = event["account_id"]
    night.accounts[acc] += event["amount"]  # credited even into a frozen account
    return 200, _money_body("APPROVE", ["NONE"], [], [], night.accounts[acc], {},
                            f"APPROVE: incoming {event['type']} of {event['amount']} credited; no rules run.")


def _money_out(night: Night, event: dict, ts_dt, t: int):
    acc = event["account_id"]
    amount = event["amount"]
    available = night.accounts[acc]

    # step 2: frozen account
    if acc in night.frozen:
        return 200, _money_body("DECLINE", ["ACCOUNT_FROZEN"], [], [], available, {},
                                f"DECLINE: account {acc} is frozen.")
    # step 3: funds
    if available < amount:
        return 200, _money_body("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], available, {},
                                f"DECLINE: available balance {available} is lower than amount {amount}.")

    # step 4: rule engine
    ctx = FactContext(event, ts_dt, t, night.history, available,
                      night.fraud_payees, night.beneficiary_adds)
    outcome = evaluate(night.ruleset, ctx.get)
    decision = outcome.decision
    reasons = outcome.reason_codes
    matched_ids = [r.id for r in outcome.matched]

    # step 5: hold capacity (by the Dhaka hour in which the event happened)
    hour_key = dhaka(ts_dt).strftime("%Y-%m-%dT%H")
    capacity_note = ""
    if decision == "HOLD":
        used = night.hold_usage.get(hour_key, 0)
        if used >= night.hold_capacity_per_hour:
            decision = "APPROVE"
            reasons = ["HOLD_CAPACITY_EXCEEDED"]
            capacity_note = " Hold capacity for this hour was used up, so it was approved."
        else:
            night.hold_usage[hour_key] = used + 1

    # step 6: freeze
    actions = []
    if decision == "DECLINE" and any(r.decision == "DECLINE" and r.freeze for r in outcome.matched):
        actions = [{"type": "FREEZE", "account_id": acc}]
        night.frozen.add(acc)

    # step 7: apply the money effect
    receiver = None
    if event["type"] == "TRANSFER" and event.get("rail") == "INTERNAL":
        receiver = event["counterparty"]["account_id"]
    if decision == "APPROVE":
        night.accounts[acc] -= amount
        if receiver is not None:
            night.accounts[receiver] += amount
    elif decision == "HOLD":
        night.accounts[acc] -= amount  # reserved until an analyst decides
        night.holds[event["seq"]] = Hold(acc, amount, receiver)

    by = ", ".join(matched_ids) if matched_ids else "default"
    fact_txt = ", ".join(f"{k}={_fmt(v)}" for k, v in outcome.facts.items())
    explanation = f"{decision} by {by} ({', '.join(reasons)}); facts: {fact_txt or 'none'}.{capacity_note}"
    return 200, _money_body(decision, reasons, matched_ids, actions, night.accounts[acc],
                            outcome.facts, explanation)


def _fmt(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


# ---------------------------------------------------------------- verdicts
def _verdict(night: Night, event: dict):
    ref = event["ref_seq"]
    if ref >= event["seq"]:
        return  # still in the future: no effect
    ref_event = night.processed.get(ref)
    if ref_event is None:
        return  # never processed / given up: no effect
    verdict = event["verdict"]

    hold = night.holds.get(ref)
    if hold is not None and hold.open:
        hold.open = False
        if verdict == "FRAUD":
            night.accounts[hold.account_id] += hold.amount      # released
        else:
            if hold.receiver is not None:                       # captured
                night.accounts[hold.receiver] += hold.amount

    if verdict == "FRAUD" and ref_event.get("type") == "TRANSFER":
        night.fraud_payees.add(ref_event["counterparty"]["account_id"])
