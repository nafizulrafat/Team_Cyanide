"""Shared value helpers: the MISSING sentinel and dotted-path lookup."""


class _Missing:
    _inst = None

    def __new__(cls):
        if cls._inst is None:
            cls._inst = super().__new__(cls)
        return cls._inst

    def __repr__(self):
        return "MISSING"

    def __bool__(self):
        return False


MISSING = _Missing()


def get_path(obj, path: str):
    """Value at a dotted path, or MISSING if absent or null."""
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return MISSING if cur is None else cur


def to_json(v):
    """MISSING -> None for responses."""
    return None if v is MISSING else v
