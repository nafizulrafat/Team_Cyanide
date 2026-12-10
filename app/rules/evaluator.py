"""Rule evaluation (Rule Language §1.2–§1.4) and the combination of matched
rules into one decision."""
import unicodedata
from dataclasses import dataclass

from app.rules.facts import graded_in_facts
from app.rules.values import MISSING


@dataclass
class CompiledRule:
    id: str
    priority: int
    enabled: bool
    when: dict
    decision: str
    reason: str
    freeze: bool
    stop: bool


@dataclass
class Ruleset:
    version: str
    default_decision: str
    default_reason: str
    rules: list  # CompiledRule, already sorted in evaluation order

    def enabled_rules(self):
        return [r for r in self.rules if r.enabled]

    def facts_read(self) -> list:
        """Every fact an enabled rule reads, in first-seen order."""
        out: list = []
        for r in self.enabled_rules():
            for f in condition_facts(r.when):
                if f not in out:
                    out.append(f)
        return out


def sort_rules(rules: list) -> list:
    # Lower priority first; ties by id in ascending codepoint order.
    return sorted(rules, key=lambda r: (r.priority, r.id))


def condition_facts(cond: dict) -> list:
    out = []
    if "fact" in cond:
        out.append(cond["fact"])
    for key in ("all", "any"):
        for c in cond.get(key, []) or []:
            out.extend(condition_facts(c))
    if "not" in cond:
        out.extend(condition_facts(cond["not"]))
    return out


def _jtype(v):
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, int):
        return "number"
    if isinstance(v, float):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        return "array"
    if isinstance(v, dict):
        return "object"
    return "null"


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(fact_value, op: str, value) -> bool:
    if op == "is_missing":
        return fact_value is MISSING or fact_value is None
    if fact_value is MISSING or fact_value is None:
        return False
    if op in ("eq", "neq"):
        if _jtype(fact_value) != _jtype(value):
            return False
        equal = fact_value == value
        return equal if op == "eq" else not equal
    if op in ("gt", "gte", "lt", "lte"):
        if not _is_int(fact_value) or not _is_int(value):
            return False
        return {"gt": fact_value > value, "gte": fact_value >= value,
                "lt": fact_value < value, "lte": fact_value <= value}[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        ft = _jtype(fact_value)
        found = any(_jtype(el) == ft and el == fact_value for el in value)
        return found if op == "in" else not found
    if op == "contains_any":
        if not isinstance(fact_value, str) or not isinstance(value, list):
            return False
        hay = _norm(fact_value)
        return any(isinstance(el, str) and _norm(el) in hay for el in value)
    return False


def eval_condition(cond: dict, get_fact) -> bool:
    if "all" in cond:
        return all(eval_condition(c, get_fact) for c in cond["all"])
    if "any" in cond:
        return any(eval_condition(c, get_fact) for c in cond["any"])
    if "not" in cond:
        return not eval_condition(cond["not"], get_fact)
    return eval_leaf(get_fact(cond["fact"]), cond.get("op"), cond.get("value"))


SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


@dataclass
class RuleOutcome:
    decision: str
    reason_codes: list
    matched: list      # CompiledRule objects in evaluation order
    facts: dict


def evaluate(ruleset: Ruleset, get_fact) -> RuleOutcome:
    """Run the live ruleset for one event.

    Combination of several matched rules -- NOT stated explicitly in the
    problem documents; this is the one place that decides it:
      * decision     = the most severe decision among matched rules
                       (DECLINE > HOLD > APPROVE); default if none matched.
      * reason_codes = reasons of the matched rules, in evaluation order,
                       without duplicates and without NONE; ["NONE"] if empty.
    """
    matched = []
    for rule in ruleset.enabled_rules():
        if eval_condition(rule.when, get_fact):
            matched.append(rule)
            if rule.stop:
                break

    # facts: every feature / built-in fact any enabled rule reads (not event.*).
    facts = {}
    for name in ruleset.facts_read():
        if graded_in_facts(name):
            v = get_fact(name)
            facts[name] = None if v is MISSING else v

    if not matched:
        reason = ruleset.default_reason
        return RuleOutcome(ruleset.default_decision, [reason] if reason else ["NONE"], [], facts)

    decision = max((r.decision for r in matched), key=lambda d: SEVERITY[d])
    reasons = []
    for r in matched:
        if r.reason != "NONE" and r.reason not in reasons:
            reasons.append(r.reason)
    return RuleOutcome(decision, reasons or ["NONE"], matched, facts)
