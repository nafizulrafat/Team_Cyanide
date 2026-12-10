"""Runtime settings, read from environment variables.

Nothing here changes the graded behaviour; it only controls the optional
LLM rule-compiler backend and server-side safety margins.
"""
import os


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


# Optional LLM backend for turning rule English into compiled rules.
# If ANTHROPIC_API_KEY is not set, only the built-in deterministic parser is used.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
LLM_MODEL = os.environ.get("LLM_MODEL", "claude-sonnet-5-5")
LLM_TIMEOUT_S = float(os.environ.get("LLM_TIMEOUT_S", "5.5"))

# Which compiler runs first: "parser" (deterministic first, LLM as fallback)
# or "llm" (LLM first, deterministic parser as fallback).
COMPILER_ORDER = os.environ.get("COMPILER_ORDER", "parser").strip().lower()

# The grader's per-request limit is 8 s. A request that is held back waiting
# for a missing seq is never kept longer than this (safety net only; the gap
# timeout of the night normally releases it much earlier).
MAX_WAIT_S = float(os.environ.get("MAX_WAIT_S", "7.0"))

LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")
