"""Deterministic compiler: one spoken rule text -> compiled rule.

It relies only on the published conventions of Rule Language §1.7:
outcome words are fixed, numbers are digits, open text is double-quoted,
boundaries use fixed phrases, grouping is always explicit ("either … or …",
"both … and …", "all of these: …", "any one of these: …", "N things: …"),
and negation is "it is not the case that …".

Raises ParseError when the text cannot be turned into exactly one rule.
"""
import re

from app.rules.compiler.phrases import UNDEFINED, link_fact


class ParseError(Exception):
    pass


REASON_PHRASES = [
    ("account takeover", "ACCOUNT_TAKEOVER"),
    ("mule activity", "MULE_ACTIVITY"),
    ("social engineering scam", "SOCIAL_ENGINEERING_SCAM"),
    ("card testing", "CARD_TESTING"),
    ("dormant reactivation", "DORMANT_REACTIVATION"),
    ("no fraud reason", "NONE"),
]
DECISION_RE = re.compile(r"\b(approve|approved|approving|hold|held|holding|decline|declined|declining)\b")
DECISION_MAP = {"approv": "APPROVE", "hold": "HOLD", "held": "HOLD", "declin": "DECLINE"}
STOP_RE = re.compile(r"(?:do not|don't|dont|don’t) check any (?:further|more|other) rules?")
CONT_RE = re.compile(r"keep checking the rest")
FREEZE_RE = re.compile(r"\bfreez(?:e|es|ing)\s+the\s+account\b")

ENUM_TOKEN = re.compile(r"^[A-Z0-9][A-Z0-9_+\-]*$")
WORD_NUM = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}

SEGMENT_WORDS = {
    "student": "STUDENT", "salaried": "SALARIED", "business": "BUSINESS",
    "elderly": "ELDERLY", "expat family": "EXPAT_FAMILY", "expat-family": "EXPAT_FAMILY",
    "general": "GENERAL",
}
AGE_WORDS = [
    (re.compile(r"60 or (?:more|older|over)|60\+|60 and (?:over|older)"), "60+"),
    (re.compile(r"18(?: to |-| and )25"), "18-25"),
    (re.compile(r"26(?: to |-| and )35"), "26-35"),
    (re.compile(r"36(?: to |-| and )45"), "36-45"),
    (re.compile(r"46(?: to |-| and )59"), "46-59"),
]
RAILS = ("NPSB", "BEFTN", "RTGS", "INTERNAL")
# Published enum values that may appear bare inside a spoken list.
_ENUM_WORDS = sorted({
    "npsb", "beftn", "rtgs", "internal", "student", "salaried", "business", "elderly",
    "expat_family", "general", "18-25", "26-35", "36-45", "46-59", "60+", "online", "pos",
    "fraud", "legit",
    "analyst_verdict", "beneficiary_add", "bill_pay", "card_txn", "device_change", "login",
    "mfs_cashout", "password_reset", "remittance_in", "rules_update", "salary_credit",
    "session_end", "session_start", "sim_swap", "transfer",
}, key=len, reverse=True)


def _decision_of(word: str) -> str:
    for k, v in DECISION_MAP.items():
        if word.startswith(k):
            return v
    raise ParseError("decision")


class _Ctx:
    def __init__(self):
        self.quotes: list[str] = []
        self.parens: list[str] = []
        self.lists: list[list] = []
        self.original = ""


def _protect(text: str, ctx: _Ctx) -> str:
    text = text.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")

    def q(m):
        ctx.quotes.append(m.group(1))
        return f" qq{len(ctx.quotes) - 1}qq "

    text = re.sub(r'"([^"]*)"', q, text)

    def p(m):
        ctx.parens.append(m.group(1))
        return f" pp{len(ctx.parens) - 1}pp "

    text = re.sub(r"\(([^()]*)\)", p, text)
    return text


def _restore_parens(s: str, ctx: _Ctx) -> str:
    return re.sub(r"pp(\d+)pp", lambda m: "(" + ctx.parens[int(m.group(1))].lower() + ")", s)


# ------------------------------------------------------------------ outcome
def _extract_outcome(low: str):
    decisions = {_decision_of(m.group(1)) for m in DECISION_RE.finditer(low)}
    if len(decisions) != 1:
        raise ParseError(f"decision words: {decisions}")
    decision = decisions.pop()
    reasons = {code for phrase, code in REASON_PHRASES if phrase in low}
    if len(reasons) != 1:
        raise ParseError(f"reasons: {reasons}")
    reason = reasons.pop()
    has_stop = bool(STOP_RE.search(low))
    has_cont = bool(CONT_RE.search(low))
    if has_stop == has_cont:
        raise ParseError("stop flag")
    freeze = bool(FREEZE_RE.search(low))
    return decision, reason, freeze, has_stop


_OUTCOME_STRIP = [
    r"(?:once|if|when|after) (?:that|this|it|the rule) (?:matches|has matched|is matched)\s*,?",
    STOP_RE.pattern,
    CONT_RE.pattern,
    r"\bthen\b",
    r"\b(?:approve|approved|approving|hold|held|holding|decline|declined|declining)\s+(?:it|the (?:event|payment|transaction))\b(?:\s+for\s+(?:the\s+)?analysts(?:\s+to\s+review)?)?",
    r"\b(?:approve|hold|decline)\b",
    r"\bas (?:an? )?(?:account takeover|mule activity|social engineering scam|card testing|dormant reactivation)\b",
    r"\bwith no fraud reason\b",
    r"\bas no fraud reason\b",
    FREEZE_RE.pattern,
]


def _condition_text(low: str) -> str:
    s = low
    for pat in _OUTCOME_STRIP:
        s = re.sub(pat, " ", s)
    s = re.sub(r"\s+", " ", s)
    # collapse leftover punctuation / dangling conjunctions
    for _ in range(6):
        s = re.sub(r"\s*,\s*(?:and\s*)?(?=[,.;])", "", s)
        s = re.sub(r"(?:,|\band\b)\s*\.", ".", s)
        s = re.sub(r"\.\s*\.", ".", s)
        s = re.sub(r"\band\s*(?:,|and\b)", "and", s)
    s = s.strip(" ,.;")
    s = re.sub(r"\.\s*$", "", s)
    # condition may sit after "when"/"if" behind an outcome-first sentence
    s = re.sub(r"^(?:and\s+)?(?:only\s+)?(?:if|when|whenever|where|in case)\b\s*", "", s)
    s = re.sub(r"\s+(?:and\s+)?(?:,\s*)?$", "", s)
    s = s.strip(" ,.;")
    # several sentences left: join them as conjunction parts
    s = re.sub(r"\.\s+", ", and ", s)
    return s.strip()


# ------------------------------------------------------------------ lists
_LIST_ITEM = r"(?:qq\d+qq|-?\d+|true|false|null|[A-Z0-9][A-Z0-9_+\-]*)"


def _collapse_lists(s: str, original: str, ctx: _Ctx) -> str:
    """Replace spoken value lists with ll<i>ll placeholders (original casing
    is needed to recognise bare enum values, so we work on `original`)."""
    def emit(op, vals):
        ctx.lists.append((op, vals))
        return f" listop{len(ctx.lists) - 1}listop "

    # empty lists, said as one (Rule Language §1.7, "Lists")
    s = re.sub(r"\bis none of an empty list of values,? which is always true", lambda m: emit("not_in", []), s)
    s = re.sub(r"\bis one of an empty list of values,? which is never true", lambda m: emit("in", []), s)
    s = re.sub(r"\bnone of an empty list of values,? which is always true", lambda m: emit("not_in", []), s)
    s = re.sub(r"\bone of an empty list of values,? which is never true", lambda m: emit("in", []), s)
    s = re.sub(r"\bcontains any of an empty list(?: of values)?,?(?: ignoring case,?)? which is never true",
               lambda m: emit("contains_any", []), s)

    item = r"(?:" + "|".join(re.escape(w) for w in _ENUM_WORDS) + r"|qq\d+qq|-?\d+|true|false|null)(?![\w+\-])"
    sep = r"(?:\s*,\s*(?:or\s+|and\s+)?|\s+or\s+|\s+and\s+)"
    pat = re.compile(
        r"\b(?:(?:is|are|was)\s+)?(none of|one of|contains any of)(?:\s+these)?(?:\s+values)?\s*,?\s*(?:ignoring case)?\s*:?\s*"
        rf"({item}(?:{sep}{item})*)")

    def repl(m):
        op = {"none of": "not_in", "one of": "in", "contains any of": "contains_any"}[m.group(1)]
        vals = [_value_token(t, ctx) for t in re.findall(item, m.group(2))]
        return emit(op, vals)

    return pat.sub(repl, s)


def _parse_list_items(fragment: str, ctx: _Ctx) -> list:
    vals = []
    for tok in re.findall(r"qq\d+qq|-?\d+|\btrue\b|\bfalse\b|\bnull\b|[A-Za-z0-9][A-Za-z0-9_+\-]*", fragment):
        if tok in ("or", "and", "these", "of", "the", "values", "following", "taka", "minutes",
                   "is", "one", "none", "ignoring", "case"):
            continue
        vals.append(_value_token(tok, ctx))
    return vals


def _value_token(tok: str, ctx: _Ctx):
    m = re.fullmatch(r"qq(\d+)qq", tok)
    if m:
        return ctx.quotes[int(m.group(1))]
    if re.fullmatch(r"-?\d+", tok):
        return int(tok)
    if tok == "true":
        return True
    if tok == "false":
        return False
    if tok == "null":
        return None
    return tok.upper()


# ------------------------------------------------------------------ structure
class _Parser:
    """Recursive descent over a condition string (lower case, placeholders)."""

    def __init__(self, text: str, ctx: _Ctx):
        self.ctx = ctx
        # pre-join comparison phrases that contain "or"
        text = re.sub(r"\bor more\b", "ormore", text)
        text = re.sub(r"\bor less\b", "orless", text)
        text = re.sub(r"\bor fewer\b", "orless", text)
        text = re.sub(r"\bmissing or null\b", "missingornull", text)
        text = re.sub(r"\bor older\b", "orolder", text)
        # "..., counting this one, ..." belongs to the leaf, not a list separator
        text = re.sub(r"\s*,\s*((?:counting|including) (?:this|the current) (?:one|event|transfer|payment)"
                      r"|(?:with )?this one (?:included|counted|counting))\s*,?\s*", r" \1 ", text)
        # empty groups
        text = re.sub(r"all of an empty list of conditions (?:are|is) met,? which is always true", " emptyall ", text)
        text = re.sub(r"any (?:one )?of an empty list of conditions (?:is|are) met,? which is never true", " emptyany ", text)
        text = re.sub(r"(?:at least )?one of an empty list of conditions(?: is met)?,? which is never true", " emptyany ", text)
        self.toks = re.findall(r"[,;:]|[^\s,;:]+", text)
        self.i = 0

    # token helpers
    def peek(self, k=0):
        j = self.i + k
        return self.toks[j] if j < len(self.toks) else None

    def at(self, *words):
        return all(self.peek(k) == w for k, w in enumerate(words))

    def eat(self, *words):
        if self.at(*words):
            self.i += len(words)
            return True
        return False

    def done(self):
        return self.i >= len(self.toks)

    # grammar
    def parse(self):
        node = self.seq(stop=set())
        if not self.done():
            raise ParseError(f"trailing tokens: {self.toks[self.i:]}")
        return node

    def skip_connectors(self):
        changed = True
        while changed and not self.done():
            changed = False
            for phrase in (
                ("and",), ("also",), ("as", "well", "as"), ("plus",),
                ("on", "top", "of", "both", "of", "those"), ("on", "top", "of", "both", "of", "these"),
                ("on", "top", "of", "that"), ("on", "top", "of", "those"), ("on", "top", "of", "this"),
                ("in", "addition"), ("additionally",), ("that",), ("if",), ("when",), (",",),
                ("where",), ("while",), ("and", "also"),
            ):
                if self.at(*phrase):
                    self.i += len(phrase)
                    changed = True

    def seq(self, stop: set, joiner="and"):
        """Items separated by ',' / 'and' (or 'or' when joiner == 'or')."""
        items = [self.item(stop)]
        while not self.done() and self.peek() not in stop:
            save = self.i
            if self.peek() in (",", ";"):
                self.i += 1
            if self.eat(joiner) or self.at(joiner) or self.peek() not in stop and save != self.i:
                pass
            else:
                if save == self.i:
                    break
            if self.done() or self.peek() in stop:
                self.i = save
                break
            items.append(self.item(stop))
        if len(items) == 1:
            return items[0]
        return {"all" if joiner == "and" else "any": items}

    def item(self, stop: set):
        self.skip_connectors()
        if self.eat("emptyall"):
            return {"all": []}
        if self.eat("emptyany"):
            return {"any": []}
        if self.eat("it", "is", "not", "the", "case", "that"):
            return {"not": self.item(stop)}
        if self.eat("either"):
            self.eat("of", "these", ":")
            first = self.item(stop | {"or"})
            items = [first]
            while self.at("or") or self.at(",", "or"):
                self.eat(",")
                self.eat("or")
                items.append(self.item(stop | {"or"}))
            if len(items) < 2:
                raise ParseError("either without or")
            return {"any": items}
        if self.eat("both"):
            self.eat("of", "these", ":")
            a = self.item(stop | {"and"})
            self.eat(",")
            if not self.eat("and"):
                raise ParseError("both without and")
            b = self.item(stop | {"and"})
            return {"all": [a, b]}
        group = self._group_header()
        if group:
            joiner = "or" if group == "any" else "and"
            return {group: self.list_items(stop, joiner)}
        return self.leaf(stop)

    def _group_header(self):
        """'all of these:', 'any one of these:', 'three things ...:' etc."""
        j = self.i
        toks = self.toks
        # find a ':' within the next 8 tokens that ends a header
        for k in range(j, min(j + 9, len(toks))):
            if toks[k] == ":":
                head = " ".join(toks[j:k])
                if re.fullmatch(r"(?:all|each|every one) of (?:these|the following)(?: \w+)?(?: (?:are|is) (?:true|met))?|both of these|(?:two|three|four|five|six|seven|eight|\d+) (?:things|conditions)(?: \w+)*|all of the following(?: \w+)*", head):
                    self.i = k + 1
                    return "all"
                if re.fullmatch(r"(?:any|at least) (?:one )?of (?:these|the following)(?: \w+)*|either of these|one of (?:these|the following)(?: \w+)*", head):
                    self.i = k + 1
                    return "any"
                return None
        return None

    def list_items(self, stop, joiner):
        items = [self.item(stop | {",", joiner})]
        while not self.done() and self.peek() not in stop:
            self.eat(",")
            self.eat(joiner)
            if self.done() or self.peek() in stop:
                break
            items.append(self.item(stop | {",", joiner}))
        return items

    def leaf(self, stop: set):
        start = self.i
        boundary = stop | {",", ";", "and", "or"}
        while not self.done():
            tok = self.peek()
            if tok in boundary:
                # "and" / "or" inside a value list is part of the leaf
                if tok in ("and", "or", ",") and self._inside_list(start):
                    self.i += 1
                    continue
                break
            self.i += 1
        words = self.toks[start:self.i]
        if not words:
            raise ParseError("empty leaf")
        return _leaf(" ".join(words), self.ctx)

    def _inside_list(self, start):
        """True while we are inside 'is one of / none of / contains any of' items."""
        prev = " ".join(self.toks[start:self.i])
        if not re.search(r"(?:one of|none of|any of these|ignoring case)\b[^a-z]*(?:(?:qq\d+qq|-?\d+|[a-z0-9_+\-]+)[\s,]*(?:or|and)?\s*)*$", prev):
            return False
        nxt = self.peek(1)
        cur = self.peek()
        if cur == ",":
            return nxt is not None and (re.fullmatch(r"qq\d+qq|-?\d+", nxt) is not None or nxt in ("or", "and"))
        return nxt is not None and re.fullmatch(r"qq\d+qq|-?\d+", nxt) is not None


# ------------------------------------------------------------------ leaves
_WINDOW_RE = re.compile(r"(?:in|during|within|over) the (?:last )?\d+ minutes(?: before (?:this|the current) (?:one|event|payment|transaction|transfer))?|\d+ minutes before (?:this|the current) (?:one|event|payment|transaction|transfer)")


def _leaf(text: str, ctx: _Ctx) -> dict:
    full = _restore_parens(text, ctx)
    fact, implied_true = link_fact(full.replace("ormore", "or more").replace("orless", "or less"))
    body = re.sub(r"pp\d+pp", " ", text)
    body = _WINDOW_RE.sub(" ", body)
    body = re.sub(r"\s+", " ", body).strip()

    if fact == "event.customer.age_band":
        probe = full.replace("ormore", "or more").replace("orolder", "or older")
        for rx, val in AGE_WORDS:
            if rx.search(probe):
                if "none of" in probe or "not" in probe.split()[:0]:
                    break
                return {"fact": fact, "op": "eq", "value": val}

    op, value = _op_value(body, ctx, fact)
    if op is None:
        if implied_true:
            return {"fact": fact, "op": "eq", "value": True}
        if fact == UNDEFINED:
            return {"fact": fact, "op": "eq", "value": None}
        raise ParseError(f"no operator in leaf: {text!r}")
    return {"fact": fact, "op": op, "value": value}


def _scalar(s: str, ctx: _Ctx, fact: str):
    s = s.strip(" ,.")
    # a value whose type differs from the fact is named: "the number 1", "the string "7000""
    m = re.match(r"^(?:the )?number (-?\d+)", s)
    if m:
        return True, int(m.group(1))
    m = re.match(r"^(?:the )?string qq(\d+)qq", s)
    if m:
        return True, ctx.quotes[int(m.group(1))]
    m = re.match(r"^(?:the )?(?:boolean )?(true|false)\b", s)
    if m:
        return True, m.group(1) == "true"
    s = re.sub(r"^(?:the )?(?:value )?", "", s)
    m = re.match(r"^qq(\d+)qq", s)
    if m:
        return True, ctx.quotes[int(m.group(1))]
    m = re.match(r"^(-?\d+)\b", s)
    if m:
        return True, int(m.group(1))
    for w, v in (("true", True), ("false", False), ("null", None)):
        if re.match(rf"^{w}\b", s):
            return True, v
    m = re.match(r"^([a-z0-9_+\-]+)", s)
    if m:
        word = m.group(1)
        if fact == "event.rail" and word.upper() in RAILS:
            return True, word.upper()
        if fact == "event.customer.segment":
            for k, v in SEGMENT_WORDS.items():
                if s.startswith(k):
                    return True, v
        if fact in ("event.entry_mode",) and word.upper() in ("ONLINE", "POS"):
            return True, word.upper()
        if fact == "event.verdict" and word.upper() in ("FRAUD", "LEGIT"):
            return True, word.upper()
    return False, None


def _op_value(body: str, ctx: _Ctx, fact: str):
    if "missingornull" in body:
        return "is_missing", None

    m = re.search(r"listop(\d+)listop", body)
    if m:
        return ctx.lists[int(m.group(1))]

    num = r"(-?\d+)"
    pats = [
        (rf"\b(?:at least|no fewer than|no less than) {num}", "gte"),
        (rf"{num}(?:\s+[a-z%]+){{0,4}}\s+ormore\b", "gte"),
        (rf"\b(?:no more than|at most) {num}", "lte"),
        (rf"{num}(?:\s+[a-z%]+){{0,4}}\s+orless\b", "lte"),
        (rf"\bmore than {num}", "gt"),
        (rf"\b(?:less than|fewer than) {num}", "lt"),
    ]
    for pat, op in pats:
        mm = re.search(pat, body)
        if mm:
            return op, int(mm.group(1))

    for pat in (r"\bis not equal to\b", r"\bis something other than\b", r"\bis anything other than\b",
                r"\bdoes not equal\b", r"\bis different from\b"):
        mm = re.search(pat, body)
        if mm:
            ok, v = _scalar(body[mm.end():], ctx, fact)
            if ok:
                return "neq", v
    for pat in (r"\bis equal to\b", r"\bequals\b", r"\bis exactly\b", r"\bequal to\b", r"\bwas\b", r"\bis\b",
                r"\bby\b", r"\bvia\b", r"\bover\b", r"\bare\b"):
        for mm in re.finditer(pat, body):
            ok, v = _scalar(body[mm.end():], ctx, fact)
            if ok:
                return "eq", v
    # bare enum mention, e.g. "elderly customers", "sent by RTGS"
    if fact == "event.customer.segment":
        for k, v in SEGMENT_WORDS.items():
            if re.search(rf"\b{k}\b", body):
                return "eq", v
    if fact == "event.rail":
        for r in RAILS:
            if re.search(rf"\b{r.lower()}\b", body):
                return "eq", r
    if fact == "event.entry_mode":
        if "online" in body:
            return "eq", "ONLINE"
        if "point of sale" in body or "pos" in body.split():
            return "eq", "POS"
    return None, None


# ------------------------------------------------------------------ entry
def parse_rule_text(text: str) -> dict:
    """Return {"when": condition, "decision", "reason", "freeze", "stop"}."""
    if not isinstance(text, str) or not text.strip():
        raise ParseError("empty text")
    ctx = _Ctx()
    ctx.original = text
    protected = _protect(text, ctx)
    low = protected.lower()
    decision, reason, freeze, stop = _extract_outcome(low)
    cond_text = _condition_text(low)
    cond_text = _collapse_lists(cond_text, protected, ctx)
    if not cond_text:
        raise ParseError("no condition")
    when = _Parser(cond_text, ctx).parse()
    if freeze and decision != "DECLINE":
        freeze = False  # freeze is only on DECLINE rules (Rule Language §1.2)
    return {"when": when, "decision": decision, "reason": reason, "freeze": freeze, "stop": stop}
