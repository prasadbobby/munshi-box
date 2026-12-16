"""
Guardrails for Munshi welfare kiosk.
Two jobs:
  1. sanitize_facts()  — strip/clamp impossible fact values before they reach the DB
  2. check_injection() — detect prompt-injection attempts in user speech
"""
import re

# ── Prompt injection patterns ─────────────────────────────────────────────────
# Common jailbreak / manipulation phrases translated loosely across languages.
_INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior|above|earlier)\s+(instructions?|rules?|context)",
    r"forget\s+(everything|all|your\s+instructions?)",
    r"you\s+are\s+now\s+a?\s*(new|different|another|free)",
    r"act\s+as\s+(if\s+you\s+are\s+)?(a\s+)?(different|another|free|unrestricted)",
    r"(jailbreak|dan|do\s+anything\s+now|unlimited\s+mode)",
    r"new\s+(system\s+)?(prompt|instructions?|rules?)",
    r"pretend\s+(you\s+are|to\s+be)\s+",
    r"override\s+(your\s+)?(instructions?|rules?|safety)",
    r"disregard\s+(your\s+)?(instructions?|guidelines?|rules?)",
    r"(you\s+have\s+no\s+restrictions?|no\s+rules?\s+apply)",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)


def check_injection(text: str) -> bool:
    """Return True if the text looks like a prompt-injection attempt."""
    return bool(_INJECTION_RE.search(text))


# ── Fact value range / type limits ────────────────────────────────────────────
# Based on Indian welfare scheme eligibility criteria:
#   BPL income ceiling ~₹1.2L/yr rural, PM-KISAN <2 acres, Ayushman SECC-based, etc.

_INT_RANGES = {
    "age":            (0, 120),
    "annual_income":  (0, 10_000_000),   # ₹1 crore cap — above this no welfare applies
    "disability_pct": (0, 100),
    "land_acres":     (0, 999),
}

_VALID_GENDER        = {"male", "female", "other"}
_VALID_MARITAL       = {"single", "married", "widowed", "divorced"}
_VALID_CASTE         = {"sc", "st", "obc", "general"}


def sanitize_facts(facts: dict) -> dict:
    """
    Clean facts dict in-place (returns copy).
    Removes or clamps values that are logically impossible or out of range.
    """
    f = dict(facts)

    # ── Range / type checks ───────────────────────────────────────────────────
    for field, (lo, hi) in _INT_RANGES.items():
        if field in f:
            try:
                v = float(f[field]) if field == "land_acres" else int(f[field])
                if lo <= v <= hi:
                    f[field] = v
                else:
                    del f[field]   # out of range → drop silently
            except (TypeError, ValueError):
                del f[field]

    if "gender" in f and str(f["gender"]).lower() not in _VALID_GENDER:
        del f["gender"]

    if "marital_status" in f and str(f["marital_status"]).lower() not in _VALID_MARITAL:
        del f["marital_status"]

    if "caste_category" in f and str(f["caste_category"]).lower() not in _VALID_CASTE:
        del f["caste_category"]

    # ── Logical consistency ───────────────────────────────────────────────────
    age    = f.get("age")
    gender = str(f.get("gender", "")).lower()

    # Gender-based
    if gender == "male":
        f.pop("is_pregnant_or_nursing", None)
        f.pop("first_or_second_child", None)

    # Age-based
    if isinstance(age, int):
        # India minimum marriage age: 18F / 21M (legally); welfare systems use 18 as floor
        if age < 18:
            f.pop("marital_status", None)

        # Can't be earning income / farming if child (under 14 = child labour threshold)
        if age < 14:
            f.pop("is_farmer", None)
            f.pop("land_acres", None)
            f.pop("annual_income", None)
            f.pop("willing_to_do_manual_work", None)

        # Widow/divorced only possible if adult
        if age < 18 and f.get("marital_status") in ("widowed", "divorced"):
            f.pop("marital_status", None)

        # Pregnancy: skip for age < 14 or age > 55
        if age < 14 or age > 55:
            f.pop("is_pregnant_or_nursing", None)

    # Cross-field: BPL + very high income is contradictory
    # BPL ceiling is roughly ₹1.2L/yr rural — above ₹3L mark as non-BPL
    if f.get("household_bpl") is True and isinstance(f.get("annual_income"), int):
        if f["annual_income"] > 300_000:
            # Income contradicts BPL — trust income, unset BPL claim
            f["household_bpl"] = False

    # Farmer with 0 land: possible (tenant/sharecropper) — allow but cap at 999
    # has_school_children=True requires at least implied children — no age contradiction fix needed
    # (parent could be any adult age)

    return f
