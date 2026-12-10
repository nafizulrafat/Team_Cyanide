"""Request validation (Problem Statement §7 and §8.4).

Only checks the shape of one event. Session-dependent checks
(UNKNOWN_SESSION, UNKNOWN_ACCOUNT, PAYLOAD_MISMATCH, STALE_SEQ) live in the
session layer because they need the night's state.
"""
from app.core import errors
from app.core.timeutil import parse_date, parse_ts

EVENT_TYPES = {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE",
    "LOGIN", "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE",
    "SALARY_CREDIT", "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
}
MONEY_IN_TYPES = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY_TYPES = MONEY_IN_TYPES | MONEY_OUT_TYPES

RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {
    "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
}

# kinds used below
STR, INT, POS_INT, NONNEG_INT, BOOL, TS, OBJ, ARR = (
    "str", "int", "pos_int", "nonneg_int", "bool", "ts", "obj", "arr")

# Fields of each type besides the envelope (§7.3). memo is optional on
# TRANSFER and MFS_CASHOUT and handled separately.
TYPE_FIELDS: dict[str, list[tuple[str, str]]] = {
    "ANALYST_VERDICT": [("ref_seq", POS_INT), ("verdict", "verdict")],
    "BENEFICIARY_ADD": [("customer", "customer"), ("beneficiary", "beneficiary")],
    "BILL_PAY": [("customer", "customer"), ("account_id", STR), ("amount", POS_INT),
                 ("biller_category", STR)],
    "CARD_TXN": [("customer", "customer"), ("account_id", STR), ("amount", POS_INT),
                 ("card_id", STR), ("merchant", "merchant"), ("entry_mode", "entry_mode")],
    "DEVICE_CHANGE": [("customer", "customer"), ("old_device_id", STR), ("new_device_id", STR)],
    "LOGIN": [("customer", "customer"), ("device_id", STR), ("geo", STR), ("success", BOOL)],
    "MFS_CASHOUT": [("customer", "customer"), ("account_id", STR), ("amount", POS_INT),
                    ("agent_id", STR), ("geo", STR)],
    "PASSWORD_RESET": [("customer", "customer"), ("device_id", STR), ("method", STR)],
    "REMITTANCE_IN": [("customer", "customer"), ("account_id", STR), ("amount", POS_INT),
                      ("source_country", STR)],
    "RULES_UPDATE": [("rules", "ruleset")],
    "SALARY_CREDIT": [("customer", "customer"), ("account_id", STR), ("amount", POS_INT),
                      ("source", STR)],
    "SESSION_END": [],
    "SESSION_START": [("config", "config")],
    "SIM_SWAP": [("customer", "customer")],
    "TRANSFER": [("customer", "customer"), ("account_id", STR), ("amount", POS_INT),
                 ("rail", "rail"), ("device_id", STR), ("geo", STR),
                 ("counterparty", "counterparty")],
}
HAS_MEMO = {"TRANSFER", "MFS_CASHOUT"}

CUSTOMER_FIELDS = [
    ("id", STR), ("segment", "segment"), ("age_band", "age_band"),
    ("account_age_days", NONNEG_INT), ("last_active_days", NONNEG_INT),
    ("avg_monthly_out", NONNEG_INT), ("home_geo", STR),
]
BENEFICIARY_FIELDS = [("account_id", STR), ("bank", STR), ("name", STR)]
MERCHANT_FIELDS = [("id", STR), ("category", STR), ("country", STR)]
COUNTERPARTY_FIELDS = [("account_id", STR), ("bank", STR), ("name", STR)]


def is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _require(obj: dict, name: str):
    if name not in obj or obj[name] is None:
        raise errors.missing_field()
    return obj[name]


def _check(value, kind: str) -> None:
    """Validate a present, non-null value of the given kind."""
    if kind == STR:
        ok = isinstance(value, str)
    elif kind == INT:
        ok = is_int(value)
    elif kind == POS_INT:
        ok = is_int(value) and value > 0
    elif kind == NONNEG_INT:
        ok = is_int(value) and value >= 0
    elif kind == BOOL:
        ok = isinstance(value, bool)
    elif kind == TS:
        ok = parse_ts(value) is not None
    elif kind == OBJ:
        ok = isinstance(value, dict)
    elif kind == ARR:
        ok = isinstance(value, list)
    elif kind == "rail":
        ok = isinstance(value, str) and value in RAILS
    elif kind == "segment":
        ok = isinstance(value, str) and value in SEGMENTS
    elif kind == "age_band":
        ok = isinstance(value, str) and value in AGE_BANDS
    elif kind == "entry_mode":
        ok = isinstance(value, str) and value in ENTRY_MODES
    elif kind == "verdict":
        ok = isinstance(value, str) and value in VERDICTS
    elif kind == "customer":
        _check_block(value, CUSTOMER_FIELDS)
        ok = True
    elif kind == "beneficiary":
        _check_block(value, BENEFICIARY_FIELDS)
        ok = True
    elif kind == "merchant":
        _check_block(value, MERCHANT_FIELDS)
        ok = True
    elif kind == "counterparty":
        _check_counterparty(value)
        ok = True
    elif kind == "config":
        _check_config(value)
        ok = True
    elif kind == "ruleset":
        _check_ruleset(value)
        ok = True
    else:  # pragma: no cover - programming error
        raise ValueError(kind)
    if not ok:
        raise errors.invalid_field()


def _check_block(value, fields) -> None:
    if not isinstance(value, dict):
        raise errors.invalid_field()
    for name, kind in fields:
        _check(_require(value, name), kind)


def _check_counterparty(value) -> None:
    _check_block(value, COUNTERPARTY_FIELDS)
    # "The key itself is required" (§7.6); its value may be null.
    if "first_seen" not in value:
        raise errors.missing_field()
    fs = value["first_seen"]
    if fs is not None and parse_date(fs) is None:
        raise errors.invalid_field()


def _check_config(value) -> None:
    if not isinstance(value, dict):
        raise errors.invalid_field()
    _check(_require(value, "night_start"), TS)
    _check(_require(value, "night_end"), TS)
    _check(_require(value, "hold_capacity_per_hour"), NONNEG_INT)
    _check(_require(value, "gap_timeout_ms"), NONNEG_INT)
    accounts = _require(value, "accounts")
    if not isinstance(accounts, list):
        raise errors.invalid_field()
    for acc in accounts:
        if not isinstance(acc, dict):
            raise errors.invalid_field()
        _check(_require(acc, "account_id"), STR)
        _check(_require(acc, "customer_id"), STR)
        _check(_require(acc, "balance"), INT)
    _check(_require(value, "rules"), "ruleset")


def _check_ruleset(value) -> None:
    # Rule Language §1.1: rulesets from the grader are always well-formed and
    # never need validating. Only guard against shapes that would crash us.
    if not isinstance(value, dict):
        raise errors.invalid_field()
    rules = value.get("rules")
    if rules is not None and not isinstance(rules, list):
        raise errors.invalid_field()
    default = value.get("default")
    if default is not None and not isinstance(default, dict):
        raise errors.invalid_field()


def validate_event(event) -> None:
    """Raise ApiError(400, ...) if the event is not acceptable on its own."""
    if not isinstance(event, dict):
        raise errors.malformed_json()

    # Envelope (§7.2)
    _check(_require(event, "session_id"), STR)
    _check(_require(event, "seq"), POS_INT)
    etype = _require(event, "type")
    if not isinstance(etype, str):
        raise errors.invalid_field()
    if etype not in EVENT_TYPES:
        raise errors.unknown_type()
    ts = parse_ts(_require(event, "ts"))
    if ts is None:
        raise errors.invalid_field()
    received = parse_ts(_require(event, "received_at"))
    if received is None:
        raise errors.invalid_field()
    # §7.2: received_at is "never earlier than ts"; an earlier one is an
    # impossible value.
    if received < ts:
        raise errors.invalid_field()

    for name, kind in TYPE_FIELDS[etype]:
        _check(_require(event, name), kind)

    if etype in HAS_MEMO:
        memo = event.get("memo")
        if memo is not None and not isinstance(memo, str):
            raise errors.invalid_field()
