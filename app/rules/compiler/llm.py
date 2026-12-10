"""Optional LLM backend: rule text -> compiled rule JSON.

Used only when ANTHROPIC_API_KEY is set. Only the rule's English text is sent;
event data (memos, names, ...) never is. The model's answer is validated
against the keyword table before it is accepted.
"""
import json
import re

import httpx

from app.core import config
from app.rules.facts import ALL_KEYWORDS

SYSTEM_PROMPT = """You compile one spoken bank fraud rule into exact JSON. Output ONLY the JSON object, nothing else.

Output shape:
{"when": <condition>, "decision": "APPROVE"|"HOLD"|"DECLINE",
 "reason": "ACCOUNT_TAKEOVER"|"MULE_ACTIVITY"|"SOCIAL_ENGINEERING_SCAM"|"CARD_TESTING"|"DORMANT_REACTIVATION"|"NONE",
 "freeze": bool, "stop": bool}
<condition> = {"fact": <keyword>, "op": <op>, "value": <value>} | {"all": [...]} | {"any": [...]} | {"not": <condition>}
ops: eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing.

Conventions the text always follows:
- "X or more"/"at least X" = gte; "X or less"/"no more than X" = lte; "more than X" = gt; "less than X" = lt.
- "is not equal to"/"is something other than" = neq. "it is not the case that ..." = not over the group it covers. "is missing or null" = is_missing (value null).
- "is one of" = in, "is none of" = not_in (keep every element, in order). "contains any of these, ignoring case: ..." = contains_any.
- Quoted values are strings copied exactly. Numbers are integers. "the number 1" is the integer 1, "the string \\"7000\\"" is the string "7000". true/false/null are JSON literals.
- Plain-word enum values map to exactly one published value: rails NPSB, BEFTN, RTGS, INTERNAL; segments STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL; age bands 18-25, 26-35, 36-45, 46-59, 60+ ("aged 60 or more" = eq "60+"); entry modes ONLINE, POS; verdicts FRAUD, LEGIT.
- Grouping is explicit: "both ... and ...", "either ... or ...", "all of these: ...", "any one of these: ...", "N things: ...". An empty group: "all of an empty list of conditions are met, which is always true" = {"all": []}; "... which is never true" = {"any": []}.
- A plain statement of a boolean fact means eq true (e.g. "it's a transfer to a payee they have never paid before" = counterparty.is_new eq true).
- Outcome words: approve/hold/decline; reason "as an account takeover", "as mule activity", "as a social engineering scam", "as card testing", "as a dormant reactivation", "with no fraud reason" (NONE); "freeze the account" = freeze true (only on DECLINE); "don't check any further rules" = stop true; "keep checking the rest" = stop false.
- If a phrase names something with no keyword below (for example a risk score, or a window the table does not list), use the fact name "undefined". Never invent keywords. Never add conditions that are not said.

Keywords:
Event fields: event.type, event.amount, event.account_id, event.customer.id, event.customer.segment, event.customer.age_band, event.customer.account_age_days, event.customer.last_active_days, event.customer.avg_monthly_out, event.customer.home_geo, event.geo, event.device_id, event.rail, event.memo, event.counterparty.account_id, event.counterparty.bank, event.counterparty.name, event.counterparty.first_seen, event.agent_id, event.card_id, event.merchant.id, event.merchant.category, event.merchant.country, event.entry_mode, event.biller_category, event.source (who paid the salary), event.source_country, event.success (login worked), event.old_device_id, event.new_device_id, event.method (password reset method), event.beneficiary.account_id, event.beneficiary.bank, event.beneficiary.name, event.ref_seq, event.verdict.
Built-ins: account.balance (what the customer could still spend just before this event); txn.hour (Dhaka hour 0-23); txn.geo_is_home (event made in the customer's usual city/district); txn.amount_pct_of_monthly_avg (amount as a whole percent of the average monthly outgoing amount); counterparty.is_new (payee never paid before); counterparty.first_seen_days (days since the customer first paid this payee); counterparty.confirmed_fraud (analysts confirmed the payee as a fraudster); counterparty.mins_since_beneficiary_add (minutes since this customer last added this payee as a beneficiary).
Features ("outgoing payments" always means transfers, MFS cash-outs, card payments or bill payments; "before this one" = current event not counted unless the keyword says it is):
f.agents_90m different MFS agents among the account's MFS cash-outs in the 90 minutes (this one counts too);
f.bills_20m bill payments of the account in 20 min before;
f.card_30m / f.card_cnt_5m / f.card_count_10m / f.card_txn_15m card payments of the same card in 30 / 5 / 10 / 15 min before;
f.card_max_120m largest card payment of the same card in 120 min (this one counts too); f.card_max_30m largest card payment of the same card in 30 min before;
f.small_card_10m card payments of the same card of at most 100 Taka in 10 min before;
f.cash_count_60m MFS cash-outs of the same customer in 60 min before; f.cash_max_45m largest MFS cash-out of the account in 45 min before; f.cashouts_10m MFS cash-outs of the account in 10 min before;
f.cp_senders_30m different sending accounts of transfers to the same payee account in 30 min (this one counts too); f.payers_60m same but 60 min before, this one not counted; f.senders_15m same, 15 min, this one counts; f.senders_to_cp_60m same, 60 min, this one counts;
f.cust_amt_60m total amount of the customer's transfers or logins in 60 min before;
f.dev_big_60m transfers or MFS cash-outs of at least 10000 from the same device in 60 min before; f.dev_fail_30m failed logins on the same device in 30 min before; f.dev_people_60m different customers with logins or transfers on the same device in 60 min before; f.devices_60m different devices the customer logged in from in 60 min before;
f.failed_25m and f.failed_logins_20m / f.failed_logins_30m / f.failed_logins_45m / f.failed_logins_60m failed logins of the customer in N min before;
f.last_memo memo of the account's latest earlier transfer; f.last_out_memo memo of the latest earlier transfer or MFS cash-out; f.last_reset_method method of the customer's latest earlier password reset; f.new_device new device of the customer's latest earlier device change;
f.mins_since_device_change, f.mins_since_fail (latest failed login), f.mins_since_login (latest successful login), f.mins_since_out (latest outgoing payment of the account), f.mins_since_reset, f.mins_since_sim_swap: whole minutes since;
f.out_cnt_60m and f.out_count_10m / 15m / 20m / 25m / 30m: outgoing payments of the account in N min before;
f.out_sum_15m / 30m / 60m / 90m: total amount of outgoing payments of the account in N min before; f.out_sum_30m_inc: same for 30 min with this one counted;
f.out_new_sum_90m total amount of the account's transfers to never-paid-before payees in 90 min before;
f.tr_max_60m largest transfer of the account in 60 min before.
"""

_OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}


class LlmError(Exception):
    pass


def _check_cond(c, depth=0):
    if depth > 8 or not isinstance(c, dict):
        raise LlmError("bad condition")
    if "all" in c or "any" in c:
        key = "all" if "all" in c else "any"
        if not isinstance(c[key], list):
            raise LlmError("bad group")
        for x in c[key]:
            _check_cond(x, depth + 1)
        return
    if "not" in c:
        _check_cond(c["not"], depth + 1)
        return
    if c.get("op") not in _OPS or not isinstance(c.get("fact"), str):
        raise LlmError("bad leaf")
    if c["fact"] not in ALL_KEYWORDS:
        c["fact"] = "__undefined__"


def validate_compiled(obj) -> dict:
    if not isinstance(obj, dict):
        raise LlmError("not an object")
    if obj.get("decision") not in ("APPROVE", "HOLD", "DECLINE"):
        raise LlmError("decision")
    if obj.get("reason") not in ("ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
                                 "CARD_TESTING", "DORMANT_REACTIVATION", "NONE"):
        raise LlmError("reason")
    if not isinstance(obj.get("stop"), bool):
        raise LlmError("stop")
    obj["freeze"] = bool(obj.get("freeze")) and obj["decision"] == "DECLINE"
    _check_cond(obj.get("when"))
    return {k: obj[k] for k in ("when", "decision", "reason", "freeze", "stop")}


async def compile_with_llm(text: str, client: httpx.AsyncClient) -> dict:
    if not config.ANTHROPIC_API_KEY:
        raise LlmError("no api key")
    resp = await client.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "x-api-key": config.ANTHROPIC_API_KEY,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        json={
            "model": config.LLM_MODEL,
            "max_tokens": 1500,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": f"Rule text:\n{text}"}],
        },
        timeout=config.LLM_TIMEOUT_S,
    )
    if resp.status_code != 200:
        raise LlmError(f"http {resp.status_code}")
    data = resp.json()
    out = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    m = re.search(r"\{.*\}", out, re.S)
    if not m:
        raise LlmError("no json")
    return validate_compiled(json.loads(m.group(0)))
