"""Facts a rule can read (Rule Language §1.5 and §2): event fields,
built-in facts and features. Anything else is missing."""
from app.core.timeutil import dhaka, parse_date
from app.rules.features import FEATURES, compute_feature
from app.rules.values import MISSING, get_path

MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}

# Event-field keywords of the keyword table (Rule Language §2, "Event fields").
EVENT_FIELDS = {
    "event.type", "event.amount", "event.account_id", "event.customer.id",
    "event.customer.segment", "event.customer.age_band",
    "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo", "event.geo",
    "event.device_id", "event.rail", "event.memo", "event.counterparty.account_id",
    "event.counterparty.bank", "event.counterparty.name",
    "event.counterparty.first_seen", "event.agent_id", "event.card_id",
    "event.merchant.id", "event.merchant.category", "event.merchant.country",
    "event.entry_mode", "event.biller_category", "event.source",
    "event.source_country", "event.success", "event.old_device_id",
    "event.new_device_id", "event.method", "event.beneficiary.account_id",
    "event.beneficiary.bank", "event.beneficiary.name", "event.ref_seq",
    "event.verdict",
}

BUILTIN_FACTS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days",
    "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add",
}

ALL_KEYWORDS = EVENT_FIELDS | BUILTIN_FACTS | set(FEATURES)


def is_keyword(name: str) -> bool:
    return name in ALL_KEYWORDS


def graded_in_facts(name: str) -> bool:
    """Features and built-in facts are echoed in `facts`; event.* are not."""
    return name in BUILTIN_FACTS or name in FEATURES


class FactContext:
    """Everything needed to compute facts for one event that reached the rules."""

    def __init__(self, event, ts_dt, cur_t, history, available_before,
                 fraud_payees, beneficiary_adds):
        self.event = event
        self.ts_dt = ts_dt
        self.cur_t = cur_t
        self.history = history
        self.available_before = available_before
        self.fraud_payees = fraud_payees
        self.beneficiary_adds = beneficiary_adds  # (customer_id, account_id) -> last epoch
        self._cache: dict = {}

    def get(self, name: str):
        if name not in self._cache:
            self._cache[name] = self._compute(name)
        return self._cache[name]

    def _compute(self, name: str):
        ev = self.event
        etype = ev.get("type")
        if name in EVENT_FIELDS:
            return get_path(ev, name[len("event."):])
        if name in FEATURES:
            return compute_feature(name, ev, self.cur_t, self.history)
        if name not in BUILTIN_FACTS:
            return MISSING

        money_out = etype in MONEY_OUT
        is_transfer = etype == "TRANSFER"
        if name == "account.balance":
            return self.available_before if money_out else MISSING
        if name == "txn.hour":
            return dhaka(self.ts_dt).hour if money_out else MISSING
        if name == "txn.geo_is_home":
            if not money_out:
                return MISSING
            geo = get_path(ev, "geo")
            home = get_path(ev, "customer.home_geo")
            if geo is MISSING or home is MISSING:
                return MISSING
            return geo == home
        if name == "txn.amount_pct_of_monthly_avg":
            if not money_out:
                return MISSING
            amount = ev.get("amount")
            avg = get_path(ev, "customer.avg_monthly_out")
            if avg is MISSING:
                return MISSING
            return (amount * 100) // max(1, avg)
        if not is_transfer:
            return MISSING
        cp = ev.get("counterparty") or {}
        if name == "counterparty.is_new":
            return cp.get("first_seen") is None
        if name == "counterparty.first_seen_days":
            fs = parse_date(cp.get("first_seen"))
            if fs is None:
                return MISSING
            return (dhaka(self.ts_dt).date() - fs).days
        if name == "counterparty.confirmed_fraud":
            return cp.get("account_id") in self.fraud_payees
        if name == "counterparty.mins_since_beneficiary_add":
            key = (get_path(ev, "customer.id"), cp.get("account_id"))
            t = self.beneficiary_adds.get(key)
            if t is None:
                return MISSING
            return (self.cur_t - t) // 60
        return MISSING  # pragma: no cover
