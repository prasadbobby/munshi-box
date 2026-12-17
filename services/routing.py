"""Who handles a complaint, by when, and who it escalates to when that deadline passes.

ponytail: a hand-written directory for the states the kiosk serves. Verify office names and numbers with the
district before going live; add a state by adding one entry to CHAINS (+ ACB/portal).
"""
from datetime import datetime, timedelta

# Escalation ladder per state: level 0 handles it, each missed deadline moves it one level up.
CHAINS = {
    "Andhra Pradesh": ["Welfare & Education Assistant, Village/Ward Secretariat",
                       "Mandal Parishad Development Officer (MPDO)",
                       "District Collector, PGRS grievance cell"],
    "Telangana":      ["Panchayat Secretary, Gram Panchayat",
                       "Mandal Parishad Development Officer (MPDO)",
                       "District Collector, Prajavani"],
    "Bihar":          ["Panchayat Sachiv, Gram Panchayat",
                       "Block Development Officer (BDO)",
                       "District Public Grievance Redressal Officer"],
}
DEFAULT_CHAIN = ["Gram Panchayat Secretary", "Block Development Officer (BDO)", "District Collector"]

PORTAL = {
    "Andhra Pradesh": {"portal": "PGRS (pgrs.ap.gov.in)", "helpline": "1902"},
    "Telangana":      {"portal": "Prajavani, District Collectorate", "helpline": None},
    "Bihar":          {"portal": "Lok Shikayat (lokshikayat.bihar.gov.in)", "helpline": None},
}
CENTRAL_PORTAL = {"portal": "CPGRAMS (pgportal.gov.in)", "helpline": None}

# Bribe demands skip the welfare ladder and go to the anti-corruption bureau.
ACB = {
    "Andhra Pradesh": {"office": "Anti-Corruption Bureau, Andhra Pradesh", "helpline": "14400"},
    "Telangana":      {"office": "Anti-Corruption Bureau, Telangana", "helpline": "1064"},
}
DEFAULT_ACB = {"office": "State Vigilance / Anti-Corruption Bureau", "helpline": None}

# Central schemes with their own national helpline.
SCHEME_HELPLINE = {"pm-kisan": "155261", "pm kisan": "155261", "ayushman": "14555", "pm-jay": "14555"}

SLA_DAYS = {"bribe_demand": 7, "payment_not_received": 15, "application_pending": 15,
            "document_problem": 15, "application_rejected": 30, "other": 21}


def route(issue_type: str, state: str | None, scheme: str | None) -> dict:
    """Routing decided once, when the ticket is filed."""
    if issue_type == "bribe_demand":
        acb = ACB.get(state or "", DEFAULT_ACB)
        chain, helpline = [acb["office"]], acb["helpline"]
        portal = "Complaint to the ACB (anonymous allowed)"
    else:
        chain = CHAINS.get(state or "", DEFAULT_CHAIN)
        p = PORTAL.get(state or "", CENTRAL_PORTAL)
        portal, helpline = p["portal"], p["helpline"]
        s = (scheme or "").lower()
        helpline = next((h for k, h in SCHEME_HELPLINE.items() if k in s), helpline)
    return {"chain": chain, "portal": portal, "helpline": helpline,
            "sla_days": SLA_DAYS.get(issue_type, 21), "state": state}


def start_at(chain: list[str], office: str) -> list[str]:
    """A letter names the office to appeal to: start there and escalate only upward from it."""
    o = office.lower()
    i = next((i for i, c in enumerate(chain) if c.split(" (")[0].split(",")[0].lower() in o or o in c.lower()), None)
    return [office] + (chain[i + 1:] if i is not None else chain)


def status_view(g: dict, now: datetime | None = None) -> dict:
    """Live escalation, computed on read: each missed deadline moves the ticket one office up."""
    r = g.get("routing")
    if not r:
        return {}
    now = now or datetime.utcnow()
    sla = timedelta(days=r["sla_days"])
    created = g["created_at"]
    open_ = g.get("status") in ("open", "in_progress")
    steps = int((now - created) / sla) if open_ else 0
    level = min(steps, len(r["chain"]) - 1)
    return {
        "office": r["chain"][level],
        "level": level,
        "escalated": level > 0,
        "overdue": open_ and steps >= len(r["chain"]),
        "due_at": created + sla * (level + 1),
        "chain": r["chain"], "portal": r["portal"], "helpline": r["helpline"], "sla_days": r["sla_days"],
    }


if __name__ == "__main__":  # self-check: python -m services.routing
    t0 = datetime(2026, 1, 1)
    g = {"created_at": t0, "status": "open", "routing": route("payment_not_received", "Andhra Pradesh", "YSR Pension")}
    assert status_view(g, t0 + timedelta(days=3))["level"] == 0
    v = status_view(g, t0 + timedelta(days=16))
    assert v["level"] == 1 and v["escalated"] and "MPDO" in v["office"] and not v["overdue"]
    assert status_view(g, t0 + timedelta(days=50))["overdue"]
    assert status_view({**g, "status": "resolved"}, t0 + timedelta(days=50))["level"] == 0
    b = route("bribe_demand", "Andhra Pradesh", None)
    assert b["helpline"] == "14400" and len(b["chain"]) == 1
    assert route("payment_not_received", "Bihar", "PM-KISAN")["helpline"] == "155261"
    assert route("other", "Kerala", None)["chain"] == DEFAULT_CHAIN
    ap = CHAINS["Andhra Pradesh"]
    assert start_at(ap, "Mandal Parishad Development Officer") == ["Mandal Parishad Development Officer", ap[2]]
    assert start_at(ap, "Tahsildar, Guntur") == ["Tahsildar, Guntur"] + ap
    print("routing checks pass")
