"""
Deterministic eligibility engine.
Claude extracts facts → this engine decides eligibility.
LLM never touches the decision.
"""
from datetime import datetime, timedelta
from config import SCHEME_STALE_DAYS

OPERATORS = {
    "is":      lambda a, b: a == b,
    "is_not":  lambda a, b: a != b,
    "gte":     lambda a, b: a is not None and a >= b,
    "lte":     lambda a, b: a is not None and a <= b,
    "gt":      lambda a, b: a is not None and a > b,
    "lt":      lambda a, b: a is not None and a < b,
    "in":      lambda a, b: a in b,
    "not_in":  lambda a, b: a not in b,
    "between": lambda a, b: a is not None and b[0] <= a <= b[1],
}


def _eval_condition(cond: dict, facts: dict) -> str:
    """Returns 'met', 'not_met', or 'unknown'."""
    field = cond["field"]
    op    = cond["op"]
    val   = cond["value"]

    if field not in facts or facts[field] is None:
        return "unknown"

    fn = OPERATORS.get(op)
    if fn is None:
        return "unknown"

    return "met" if fn(facts[field], val) else "not_met"


def _is_stale(scheme: dict) -> bool:
    last = scheme.get("last_verified")
    if not last:
        return True
    dt = datetime.fromisoformat(last)
    return (datetime.utcnow() - dt).days > SCHEME_STALE_DAYS


def evaluate(scheme: dict, facts: dict) -> dict:
    """
    Returns {
      "id": scheme id,
      "name": scheme name,
      "result": "likely" | "check_at_office" | "does_not_apply",
      "reason": str,
      "documents": [...],
      "apply_at": str,
      "stale": bool
    }
    """
    statuses = [_eval_condition(c, facts) for c in scheme.get("conditions", [])]

    if "not_met" in statuses:
        result = "does_not_apply"
        reason = "One or more eligibility conditions are not met."
    elif "unknown" in statuses:
        result = "check_at_office"
        reason = "Some information could not be confirmed from speech alone."
    else:
        result = "likely"
        reason = "All known conditions appear to be met."

    stale = _is_stale(scheme)
    if stale and result != "does_not_apply":
        result = "check_at_office"
        reason += " (Record not recently verified — confirm at office.)"

    return {
        "id":        scheme["id"],
        "name":      scheme["name"],
        "name_hi":   scheme.get("name_hi", ""),
        "name_te":   scheme.get("name_te", ""),
        "result":    result,
        "reason":    reason,
        "documents": scheme.get("documents", []),
        "apply_at":  scheme.get("apply_at", ""),
        "stale":     stale,
    }


def evaluate_all(schemes: list[dict], facts: dict) -> list[dict]:
    """Evaluate every scheme and return only likely + check_at_office."""
    results = [evaluate(s, facts) for s in schemes]
    return [r for r in results if r["result"] != "does_not_apply"]
