"""
HAQ PARCHI slip generator.
Outputs structured slip data (JSON) + a plain-text version for printing.
"""
import random, string
from datetime import datetime


def _family_code() -> str:
    """Short random code — not derived from any identity number."""
    return "MB" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))


DOCUMENT_LABELS = {
    "aadhaar":                 "Aadhaar card",
    "bpl_card":                "BPL card",
    "age_proof":               "Age proof (birth certificate / school certificate)",
    "bank_passbook":           "Bank passbook (linked to Aadhaar)",
    "spouse_death_certificate":"Spouse death certificate",
    "disability_certificate":  "Disability certificate (80%+)",
    "ration_card":             "Ration card",
    "mch_card":                "Mother and Child Health card",
    "land_record":             "Land record (patta / khasra)",
    "crop_sowing_certificate": "Crop sowing certificate",
    "caste_certificate":       "Caste certificate",
    "income_certificate":      "Income certificate",
    "school_id_card":          "School ID card / bonafide letter",
    "residence_proof":         "Residence proof",
}


def generate(session: dict, scheme_results: list, doc_mismatches: list = None) -> dict:
    """
    Returns the full HAQ PARCHI as a dict.
    scheme_results: output of rules_engine.evaluate_all()
    doc_mismatches: list of {"doc1": str, "doc2": str, "field": str, "issue": str}
    """
    likely     = [r for r in scheme_results if r["result"] == "likely"]
    check_list = [r for r in scheme_results if r["result"] == "check_at_office"]

    # Collect all needed documents (deduplicated)
    all_docs = set()
    for r in likely + check_list:
        all_docs.update(r.get("documents", []))
    carry_list = [DOCUMENT_LABELS.get(d, d) for d in sorted(all_docs)]

    # Offices to visit
    offices = list({r["apply_at"] for r in likely + check_list if r.get("apply_at")})

    # Fix-first items from doc mismatches
    fix_first = []
    if doc_mismatches:
        for m in doc_mismatches:
            fix_first.append(
                f"{m.get('field','Name')} differs between {m.get('doc1','')} "
                f"and {m.get('doc2','')} - correct before going to the office."
            )

    slip = {
        "family_code":    _family_code(),
        "generated_at":   datetime.utcnow().isoformat(),
        "language":       session.get("language", "en-IN"),
        "schemes_likely": [
            {"name": r["name"], "apply_at": r["apply_at"]} for r in likely
        ],
        "schemes_check":  [
            {"name": r["name"], "reason": r["reason"], "apply_at": r["apply_at"],
             "missing": r.get("missing", []), "match_pct": r.get("match_pct")}
            for r in check_list
        ],
        "monthly_benefit_total": sum(r.get("benefit_amount_monthly") or 0 for r in likely),
        "carry_these":    carry_list,
        "fix_first":      fix_first,
        "go_to_offices":  offices,
        "reminder":       "Schemes do not need an agent. Ask at the office before paying anyone.",
    }

    # Plain text for thermal printer (58mm, ~32 chars wide)
    slip["print_text"] = _format_print(slip)
    return slip


def whatsapp_text(slip: dict) -> str:
    lines = [f"*MUNSHI BOX - HAQ PARCHI*", f"Code: {slip.get('family_code','')}", ""]
    if slip.get("schemes_likely"):
        lines.append("*Schemes that may apply:*")
        lines += [f"- {s['name']} -> {s['apply_at']}" for s in slip["schemes_likely"]]
    if slip.get("schemes_check"):
        lines.append("*Check at office:*")
        lines += [f"- {s['name']}" for s in slip["schemes_check"]]
    if slip.get("carry_these"):
        lines.append("*Carry:* " + ", ".join(slip["carry_these"]))
    if slip.get("fix_first"):
        lines.append("*Fix first:*")
        lines += [f"! {x}" for x in slip["fix_first"]]
    lines.append("")
    lines.append(slip.get("reminder", ""))
    return "\n".join(lines)


def _format_print(slip: dict) -> str:
    W = 32
    lines = [
        "MUNSHI BOX - HAQ PARCHI".center(W),
        f"Code: {slip['family_code']}".center(W),
        slip["generated_at"][:10].center(W),
        "=" * W,
    ]

    if slip["schemes_likely"]:
        lines.append("SCHEMES THAT MAY APPLY:")
        for s in slip["schemes_likely"]:
            lines += [f"* {s['name'][:W-2]}", f"  -> {s['apply_at'][:W-5]}"]

    if slip["schemes_check"]:
        lines += ["", "CHECK AT OFFICE:"]
        for s in slip["schemes_check"]:
            lines += [f"* {s['name'][:W-2]}", f"  -> {s['apply_at'][:W-5]}"]

    if slip["carry_these"]:
        lines += ["", "CARRY THESE DOCUMENTS:"]
        for d in slip["carry_these"]:
            lines.append(f"- {d[:W-2]}")

    if slip["fix_first"]:
        lines += ["", "FIX FIRST:"]
        for f in slip["fix_first"]:
            # Wrap long lines
            words = f.split()
            cur = ""
            for w in words:
                if len(cur) + len(w) + 1 > W - 2:
                    lines.append(f"! {cur}")
                    cur = w
                else:
                    cur = f"{cur} {w}".strip()
            if cur:
                lines.append(f"! {cur}")

    if slip["go_to_offices"]:
        lines += ["", "GO TO:"]
        for o in slip["go_to_offices"]:
            lines.append(f"-> {o[:W-3]}")

    lines += [
        "=" * W,
        slip["reminder"][:W],
        "Ask at office before paying.",
        "=" * W,
    ]
    return "\n".join(lines)
