"""Ruleset compilation (Rule Language §1.1, §1.8).

compile_ruleset() turns the JSON ruleset (with English texts) into a Ruleset
the evaluator can run. Each rule text is compiled once and cached, because
the same text often comes back in later nights. Backends:
  * the deterministic parser (always available, offline, repeatable);
  * an optional LLM (only if ANTHROPIC_API_KEY is set).
COMPILER_ORDER decides which runs first; the other is the fallback.
"""
import asyncio
import logging

import httpx

from app.core import config
from app.rules.compiler.llm import LlmError, compile_with_llm
from app.rules.compiler.parser import ParseError, parse_rule_text
from app.rules.evaluator import CompiledRule, Ruleset, sort_rules

log = logging.getLogger("compiler")
_cache: dict[str, dict] = {}


class CompilationFailed(Exception):
    pass


def _parse(text):
    try:
        return parse_rule_text(text)
    except ParseError as e:
        log.warning("parser failed: %s | %s", e, text)
        return None
    except Exception as e:  # parser bug must not crash the request
        log.exception("parser crashed: %s", e)
        return None


async def _llm(text, client):
    try:
        return await compile_with_llm(text, client)
    except (LlmError, httpx.HTTPError, ValueError) as e:
        log.warning("llm failed: %s", e)
        return None


async def _compile_text(text: str, client) -> dict | None:
    if text in _cache:
        return _cache[text]
    use_llm = bool(config.ANTHROPIC_API_KEY)
    if config.COMPILER_ORDER == "llm" and use_llm:
        result = await _llm(text, client) or _parse(text)
    else:
        result = _parse(text)
        if result is None and use_llm:
            result = await _llm(text, client)
    if result is not None:
        _cache[text] = result
    return result


def default_of(ruleset: dict) -> tuple[str, str]:
    d = ruleset.get("default") or {}
    return d.get("decision", "APPROVE"), d.get("reason", "NONE")


def empty_ruleset(ruleset_json: dict) -> Ruleset:
    """After a failed SESSION_START: no rules, only the default (§1.8)."""
    dec, rea = default_of(ruleset_json if isinstance(ruleset_json, dict) else {})
    return Ruleset(str((ruleset_json or {}).get("version", "")), dec, rea, [])


async def compile_ruleset(ruleset_json: dict) -> Ruleset:
    rules_json = ruleset_json.get("rules") or []
    texts = [r.get("text", "") for r in rules_json]
    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(*(_compile_text(t, client) for t in texts))
    compiled = []
    for r, res in zip(rules_json, results):
        if res is None:
            if r.get("enabled", True) is not True:
                continue  # a disabled rule is skipped completely; it cannot change any answer
            raise CompilationFailed(r.get("id"))
        compiled.append(CompiledRule(
            id=str(r.get("id")), priority=r.get("priority", 0), enabled=r.get("enabled", True) is True,
            when=res["when"], decision=res["decision"], reason=res["reason"],
            freeze=res["freeze"], stop=res["stop"]))
    dec, rea = default_of(ruleset_json)
    return Ruleset(str(ruleset_json.get("version", "")), dec, rea, sort_rules(compiled))
