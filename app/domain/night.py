"""State of one simulated night (one session_id)."""
import asyncio
from dataclasses import dataclass, field

from app.rules.evaluator import Ruleset


@dataclass
class Hold:
    account_id: str
    amount: int
    receiver: str | None  # receiving A- account for an INTERNAL transfer
    open: bool = True


@dataclass
class Night:
    session_id: str
    gap_timeout_s: float
    hold_capacity_per_hour: int
    accounts: dict                      # account_id -> available balance
    ruleset: Ruleset | None = None

    # ordering / idempotency
    next_seq: int = 1
    responses: dict = field(default_factory=dict)     # seq -> (status, body, fingerprint)
    pending: dict = field(default_factory=dict)       # seq -> (event, fingerprint, future)
    given_up: set = field(default_factory=set)
    missing_since: dict = field(default_factory=dict)  # seq -> loop time it became known missing
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    timer: asyncio.Task | None = None

    # bank state
    frozen: set = field(default_factory=set)
    holds: dict = field(default_factory=dict)          # seq -> Hold
    hold_usage: dict = field(default_factory=dict)     # "YYYY-MM-DDTHH" -> final HOLDs used
    fraud_payees: set = field(default_factory=set)
    beneficiary_adds: dict = field(default_factory=dict)  # (customer_id, account_id) -> epoch
    processed: dict = field(default_factory=dict)      # seq -> event (valid, processed)
    history: list = field(default_factory=list)        # [(event, epoch)] in seq order
