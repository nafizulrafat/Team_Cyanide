"""Phrase -> keyword linking for the deterministic rule parser.

Each leaf of a spoken condition names exactly one keyword of the table by its
meaning (Rule Language §1.7, "Names"). This module turns one leaf's words into
that keyword. If nothing fits, the leaf reads an undefined name, which is a
missing fact (Rule Language §1.6 item 5) -- never something we compute.
"""
import re

UNDEFINED = "__undefined__"

OUT4 = r"(?:outgoing payments?|transfers?,? mfs cash-?outs?,? card payments?,? (?:or|and) bill payments?)"


def _win(text: str):
    m = re.search(r"(?:in|during|within|over) the (?:last )?(\d+) minutes", text)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d+) minutes before", text)
    return int(m.group(1)) if m else None


def _pick(prefix: str, n, allowed):
    if n is None:
        return UNDEFINED
    return f"{prefix}{n}m" if n in allowed else UNDEFINED


def link_fact(t: str) -> tuple[str, bool]:
    """Return (keyword, implied_boolean_true).

    implied_boolean_true is True when the leaf states a boolean fact as a plain
    statement ("it's a transfer to a payee they have never paid before"),
    which means `fact eq true`.
    """
    t = t.lower()
    n = _win(t)
    same_card = "card" in t and ("same card" in t or "this card" in t or "the card" in t)

    # amount as a percent of the monthly average: must win over "outgoing"
    if "percent" in t or "per cent" in t:
        return "txn.amount_pct_of_monthly_avg", False

    # ---- minutes since ...  (no window; "N minutes ago")
    if "minutes ago" in t or "minutes since" in t or "minutes have passed" in t or "minutes had passed" in t:
        if "beneficiar" in t:
            return "counterparty.mins_since_beneficiary_add", False
        if "sim" in t:
            return "f.mins_since_sim_swap", False
        if "password" in t or "reset" in t:
            return "f.mins_since_reset", False
        if "device" in t and ("change" in t or "moved" in t or "switch" in t):
            return "f.mins_since_device_change", False
        if "log" in t and ("fail" in t or "unsuccessful" in t):
            return "f.mins_since_fail", False
        if "log" in t:
            return "f.mins_since_login", False
        if re.search(OUT4, t):
            return "f.mins_since_out", False
        return UNDEFINED, False

    # ---- payee / counterparty built-ins
    if "first paid" in t and "days" in t:
        return "counterparty.first_seen_days", False
    if ("never paid" in t or "not paid before" in t or "new payee" in t
            or "paid before" in t and "never" in t
            or re.search(r"\bpayee (?:is|was) (?:a )?new\b", t)
            or re.search(r"\bwhether (?:the )?payee is new\b", t)):
        return "counterparty.is_new", True
    if "confirmed" in t and ("fraud" in t):
        return "counterparty.confirmed_fraud", True

    # ---- login-based counts
    if "log" in t and ("fail" in t or "unsuccessful" in t):
        if "device" in t:
            return ("f.dev_fail_30m" if n == 30 else UNDEFINED), False
        if n == 25:
            return "f.failed_25m", False
        return _pick("f.failed_logins_", n, {20, 30, 45, 60}), False
    if "different devices" in t or "distinct devices" in t:
        return ("f.devices_60m" if n == 60 else UNDEFINED), False
    if ("different customers" in t or "distinct customers" in t) and "device" in t:
        return ("f.dev_people_60m" if n == 60 else UNDEFINED), False

    # ---- payee-account distinct senders
    if ("different" in t or "distinct" in t) and ("account" in t) and (
            "payee" in t or "same account" in t and "to" in t or "sent" in t):
        if "agent" in t:
            pass
        else:
            including = "including this" in t or "counting this" in t or "this one included" in t or "this one counts" in t
            if n == 60 and not including:
                return "f.payers_60m", False
            if n == 60 and including:
                return "f.senders_to_cp_60m", False
            if n == 15:
                return "f.senders_15m", False
            if n == 30:
                return "f.cp_senders_30m", False
            return UNDEFINED, False

    # ---- MFS cash-outs
    if "agent" in t and ("different" in t or "distinct" in t):
        return ("f.agents_90m" if n == 90 else UNDEFINED), False
    if ("cash-out" in t or "cash out" in t or "cashout" in t) and n is not None:
        if re.search(OUT4, t) and "outgoing" in t:
            pass  # four kinds named -> outgoing payments below
        elif "largest" in t or "biggest" in t or "maximum" in t or "highest" in t:
            return ("f.cash_max_45m" if n == 45 else UNDEFINED), False
        elif "customer" in t and n == 60:
            return "f.cash_count_60m", False
        elif n == 10:
            return "f.cashouts_10m", False
        elif n == 60:
            return "f.cash_count_60m", False
        else:
            return UNDEFINED, False

    # ---- card payments of the same card
    # card features always name a window; without one the leaf is about the
    # current card payment itself (entry mode, merchant, ...)
    if "card payment" in t and n is not None and not re.search(r"transfers?,? mfs", t):
        if "largest" in t or "biggest" in t or "maximum" in t or "highest" in t:
            if n == 120:
                return "f.card_max_120m", False
            if n == 30:
                return "f.card_max_30m", False
            return UNDEFINED, False
        if "100" in t and ("at most" in t or "or less" in t or "small" in t or "no more than" in t):
            return ("f.small_card_10m" if n == 10 else UNDEFINED), False
        return {30: "f.card_30m", 5: "f.card_cnt_5m", 10: "f.card_count_10m",
                15: "f.card_txn_15m"}.get(n, UNDEFINED), False
    _ = same_card

    # ---- bill payments only
    if "bill payment" in t and n is not None and not re.search(r"transfers?,? mfs", t):
        return ("f.bills_20m" if n == 20 else UNDEFINED), False

    # ---- devices: big transfers/cash-outs from same device
    if "device" in t and "10000" in t:
        return ("f.dev_big_60m" if n == 60 else UNDEFINED), False

    # ---- outgoing payments (four kinds)
    if re.search(OUT4, t) or "outgoing" in t:
        if "memo" in t:
            return "f.last_out_memo", False
        is_sum = any(w in t for w in ("total", "sum", "add up", "added up", "taka worth", "amount"))
        if is_sum and "amount is" not in t.split("outgoing")[0][-40:]:
            if "including this" in t or "counting this" in t or "this one included" in t:
                return ("f.out_sum_30m_inc" if n == 30 else UNDEFINED), False
            return _pick("f.out_sum_", n, {15, 30, 60, 90}), False
        if n == 60:
            return "f.out_cnt_60m", False
        return _pick("f.out_count_", n, {10, 15, 20, 25, 30}), False

    # ---- transfers only
    if "transfer" in t:
        if "memo" in t:
            return "f.last_memo", False
        if ("largest" in t or "biggest" in t or "maximum" in t or "highest" in t):
            return ("f.tr_max_60m" if n == 60 else UNDEFINED), False
        if ("never" in t or "new" in t) and ("total" in t or "sum" in t):
            return ("f.out_new_sum_90m" if n == 90 else UNDEFINED), False
        if ("total" in t or "sum" in t) and "login" in t:
            return ("f.cust_amt_60m" if n == 60 else UNDEFINED), False

    if "reset" in t and ("method" in t or "how" in t):
        if "latest" in t or "last" in t or "most recent" in t:
            return "f.last_reset_method", False
        return "event.method", False
    if "new device" in t and ("latest" in t or "last" in t or "most recent" in t):
        return "f.new_device", False

    # ---- built-in transaction facts
    if "percent" in t or "per cent" in t or "monthly average" in t and "%" in t:
        return "txn.amount_pct_of_monthly_avg", False
    if "home" in t and ("city" in t or "district" in t or "area" in t or "usual" in t) and (
            "made" in t or "happen" in t or "from" in t or "event" in t or "payment" in t):
        if "customer's usual city" in t and "is " in t and "geo" not in t:
            pass
        return "txn.geo_is_home", True
    if "hour" in t and ("dhaka" in t or "clock" in t):
        return "txn.hour", False
    if "balance" in t or "could still spend" in t or "available" in t:
        return "account.balance", False

    # ---- event fields
    return _event_field(t)


def _event_field(t: str) -> tuple[str, bool]:
    if "segment" in t:
        return "event.customer.segment", False
    # "the customer is elderly", "student customers": a published segment in plain words
    if "customer" in t and re.search(r"\b(?:student|salaried|business|elderly|expat[ _-]family|general)\b", t):
        return "event.customer.segment", False
    if "age band" in t or "aged" in t or "age group" in t:
        return "event.customer.age_band", False
    if "account" in t and ("opened" in t or "account age" in t or "old" in t and "days" in t):
        return "event.customer.account_age_days", False
    if "last active" in t or "inactive" in t or "since the customer was" in t:
        return "event.customer.last_active_days", False
    if "monthly" in t and ("average" in t or "outgoing" in t):
        return "event.customer.avg_monthly_out", False
    if "usual city" in t or "home city" in t or "home district" in t:
        return "event.customer.home_geo", False
    if "memo" in t:
        return "event.memo", False
    if "rail" in t or "sent by" in t or "sent over" in t or "sent via" in t:
        return "event.rail", False
    if "merchant" in t:
        if "categor" in t or "sells" in t:
            return "event.merchant.category", False
        if "country" in t:
            return "event.merchant.country", False
        return "event.merchant.id", False
    if "biller" in t or "kind of bill" in t or "bill categor" in t:
        return "event.biller_category", False
    if "entry mode" in t or "online" in t or "point of sale" in t:
        return "event.entry_mode", False
    if "source country" in t or "came from" in t or "remittance" in t and "country" in t:
        return "event.source_country", False
    if "salary" in t and ("paid" in t or "source" in t or "employer" in t):
        return "event.source", False
    if "agent" in t:
        return "event.agent_id", False
    if "card" in t:
        return "event.card_id", False
    if "payee's bank" in t or "payee bank" in t:
        return "event.counterparty.bank", False
    if "payee's name" in t or "payee name" in t:
        return "event.counterparty.name", False
    if "payee's account" in t or "payee account" in t:
        return "event.counterparty.account_id", False
    if "beneficiary" in t:
        if "bank" in t:
            return "event.beneficiary.bank", False
        if "name" in t:
            return "event.beneficiary.name", False
        return "event.beneficiary.account_id", False
    if "verdict" in t:
        return "event.verdict", False
    if "reset" in t or "method" in t:
        return "event.method", False
    if "old device" in t or "previous device" in t:
        return "event.old_device_id", False
    if "new device" in t:
        return "event.new_device_id", False
    if "device" in t:
        return "event.device_id", False
    if "login" in t and ("worked" in t or "succeed" in t or "success" in t):
        return "event.success", True
    if "amount" in t:
        return "event.amount", False
    if "event type" in t or "kind of event" in t:
        return "event.type", False
    if "where" in t or "place" in t or "city" in t or "district" in t or "geo" in t:
        return "event.geo", False
    if "customer" in t and ("id" in t or "identifier" in t):
        return "event.customer.id", False
    return UNDEFINED, False
