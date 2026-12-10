"""Features f.<name> of the keyword table (Rule Language §2), computed from
the night's history (Rule Language §1.6).

Each feature is described declaratively by a FeatureSpec; one generic
function computes them all, so every definition can be checked line by line
against the table.
"""
from dataclasses import dataclass, field
from typing import Callable

from app.rules.values import MISSING, get_path

OUT_TYPES = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


@dataclass(frozen=True)
class FeatureSpec:
    kind: str                      # count | distinct | sum | max | latest | mins_since
    types: tuple                   # event types that count
    key: str                       # dotted path shared with the current event
    window: int | None = None      # minutes, or None for "latest earlier"
    include_current: bool = False  # "the current event also counts if it qualifies"
    target: str | None = None      # field counted distinct / summed / max'd / returned
    filt: Callable[[dict], bool] | None = field(default=None, compare=False)
    empty: object = 0              # value when nothing counts (0 or MISSING)


def _failed(e):
    return e.get("success") is False


def _succeeded(e):
    return e.get("success") is True


def _big(e):
    a = e.get("amount")
    return isinstance(a, int) and not isinstance(a, bool) and a >= 10000


def _small(e):
    a = e.get("amount")
    return isinstance(a, int) and not isinstance(a, bool) and a <= 100


def _new_payee(e):
    cp = e.get("counterparty")
    return not isinstance(cp, dict) or cp.get("first_seen") is None


FEATURES: dict[str, FeatureSpec] = {
    "f.agents_90m": FeatureSpec("distinct", ("MFS_CASHOUT",), "account_id", 90, True, "agent_id"),
    "f.bills_20m": FeatureSpec("count", ("BILL_PAY",), "account_id", 20),
    "f.card_30m": FeatureSpec("count", ("CARD_TXN",), "card_id", 30),
    "f.card_cnt_5m": FeatureSpec("count", ("CARD_TXN",), "card_id", 5),
    "f.card_count_10m": FeatureSpec("count", ("CARD_TXN",), "card_id", 10),
    "f.card_max_120m": FeatureSpec("max", ("CARD_TXN",), "card_id", 120, True, "amount", empty=MISSING),
    "f.card_max_30m": FeatureSpec("max", ("CARD_TXN",), "card_id", 30, False, "amount", empty=MISSING),
    "f.card_txn_15m": FeatureSpec("count", ("CARD_TXN",), "card_id", 15),
    "f.cash_count_60m": FeatureSpec("count", ("MFS_CASHOUT",), "customer.id", 60),
    "f.cash_max_45m": FeatureSpec("max", ("MFS_CASHOUT",), "account_id", 45, False, "amount", empty=MISSING),
    "f.cashouts_10m": FeatureSpec("count", ("MFS_CASHOUT",), "account_id", 10),
    "f.cp_senders_30m": FeatureSpec("distinct", ("TRANSFER",), "counterparty.account_id", 30, True, "account_id"),
    "f.cust_amt_60m": FeatureSpec("sum", ("TRANSFER", "LOGIN"), "customer.id", 60, False, "amount"),
    "f.dev_big_60m": FeatureSpec("count", ("TRANSFER", "MFS_CASHOUT"), "device_id", 60, filt=_big),
    "f.dev_fail_30m": FeatureSpec("count", ("LOGIN",), "device_id", 30, filt=_failed),
    "f.dev_people_60m": FeatureSpec("distinct", ("LOGIN", "TRANSFER"), "device_id", 60, False, "customer.id"),
    "f.devices_60m": FeatureSpec("distinct", ("LOGIN",), "customer.id", 60, False, "device_id"),
    "f.failed_25m": FeatureSpec("count", ("LOGIN",), "customer.id", 25, filt=_failed),
    "f.last_memo": FeatureSpec("latest", ("TRANSFER",), "account_id", target="memo", empty=MISSING),
    "f.last_out_memo": FeatureSpec("latest", ("TRANSFER", "MFS_CASHOUT"), "account_id", target="memo", empty=MISSING),
    "f.last_reset_method": FeatureSpec("latest", ("PASSWORD_RESET",), "customer.id", target="method", empty=MISSING),
    "f.mins_since_device_change": FeatureSpec("mins_since", ("DEVICE_CHANGE",), "customer.id", empty=MISSING),
    "f.mins_since_fail": FeatureSpec("mins_since", ("LOGIN",), "customer.id", filt=_failed, empty=MISSING),
    "f.mins_since_login": FeatureSpec("mins_since", ("LOGIN",), "customer.id", filt=_succeeded, empty=MISSING),
    "f.mins_since_out": FeatureSpec("mins_since", OUT_TYPES, "account_id", empty=MISSING),
    "f.mins_since_reset": FeatureSpec("mins_since", ("PASSWORD_RESET",), "customer.id", empty=MISSING),
    "f.mins_since_sim_swap": FeatureSpec("mins_since", ("SIM_SWAP",), "customer.id", empty=MISSING),
    "f.new_device": FeatureSpec("latest", ("DEVICE_CHANGE",), "customer.id", target="new_device_id", empty=MISSING),
    "f.out_cnt_60m": FeatureSpec("count", OUT_TYPES, "account_id", 60),
    "f.out_new_sum_90m": FeatureSpec("sum", ("TRANSFER",), "account_id", 90, False, "amount", filt=_new_payee),
    "f.out_sum_30m_inc": FeatureSpec("sum", OUT_TYPES, "account_id", 30, True, "amount"),
    "f.payers_60m": FeatureSpec("distinct", ("TRANSFER",), "counterparty.account_id", 60, False, "account_id"),
    "f.senders_15m": FeatureSpec("distinct", ("TRANSFER",), "counterparty.account_id", 15, True, "account_id"),
    "f.senders_to_cp_60m": FeatureSpec("distinct", ("TRANSFER",), "counterparty.account_id", 60, True, "account_id"),
    "f.small_card_10m": FeatureSpec("count", ("CARD_TXN",), "card_id", 10, filt=_small),
    "f.tr_max_60m": FeatureSpec("max", ("TRANSFER",), "account_id", 60, False, "amount", empty=MISSING),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = FeatureSpec("count", ("LOGIN",), "customer.id", _n, filt=_failed)
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = FeatureSpec("count", OUT_TYPES, "account_id", _n)
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = FeatureSpec("sum", OUT_TYPES, "account_id", _n, False, "amount")


def _typed(v):
    """'values of different types differ': key distinct values by JSON type."""
    if isinstance(v, bool):
        return ("bool", v)
    if isinstance(v, (int, float)):
        return ("num", v)
    if isinstance(v, str):
        return ("str", v)
    return (type(v).__name__, repr(v))


def _is_num(v):
    return isinstance(v, int) and not isinstance(v, bool)


def compute_feature(name: str, current: dict, cur_t: int, history: list) -> object:
    """history: list of (event_dict, epoch_seconds) already processed, in seq order."""
    spec = FEATURES[name]
    key_val = get_path(current, spec.key)
    if key_val is MISSING:
        return MISSING

    def qualifies(e: dict, t: int) -> bool:
        if e.get("type") not in spec.types:
            return False
        if get_path(e, spec.key) != key_val or get_path(e, spec.key) is MISSING:
            return False
        if type(get_path(e, spec.key)) is not type(key_val):
            return False
        if spec.window is not None and not (cur_t - spec.window * 60 <= t <= cur_t):
            return False
        if spec.filt is not None and not spec.filt(e):
            return False
        return True

    if spec.kind in ("latest", "mins_since"):
        for e, t in reversed(history):
            if qualifies(e, t):
                if spec.kind == "mins_since":
                    return (cur_t - t) // 60
                v = get_path(e, spec.target)
                return MISSING if v is MISSING else v
        return spec.empty

    items = [(e, t) for e, t in history if qualifies(e, t)]
    if spec.include_current and qualifies(current, cur_t):
        items.append((current, cur_t))
    if not items:
        return spec.empty

    if spec.kind == "count":
        return len(items)
    if spec.kind == "distinct":
        vals = {_typed(get_path(e, spec.target)) for e, _ in items
                if get_path(e, spec.target) is not MISSING}
        return len(vals)
    amounts = [get_path(e, spec.target) for e, _ in items]
    amounts = [a for a in amounts if a is not MISSING and _is_num(a)]
    if spec.kind == "sum":
        return sum(amounts)
    if spec.kind == "max":
        return max(amounts) if amounts else spec.empty
    raise ValueError(spec.kind)  # pragma: no cover
