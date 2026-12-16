"""
Integrity / agent-assist flags for a session. Deterministic, explainable.
A flagged session is not rejected — it is marked for human review.
"""
from datetime import datetime, timedelta

CHANGE_LIMIT = 3          # same answer changed this many times → suspicious coaching
SAME_PERSON_LIMIT = 3     # same Aadhaar key in this many sessions within 24h → possible agent


def age_from_dob(dob: str, today: datetime | None = None) -> int | None:
    try:
        d = datetime.strptime(str(dob).strip().replace("-", "/").replace(".", "/"), "%d/%m/%Y")
    except ValueError:
        return None
    t = today or datetime.utcnow()
    return t.year - d.year - ((t.month, t.day) < (d.month, d.day))


def assess(session: dict, same_key_sessions_24h: int = 0) -> dict:
    flags = []
    facts = session.get("facts", {})
    aad   = (session.get("docs") or {}).get("aadhaar", {})

    n = session.get("injection_attempts", 0)
    if n:
        flags.append(f"Prompt-manipulation attempt detected ({n}x)")

    for field, cnt in (session.get("fact_changes") or {}).items():
        if cnt >= CHANGE_LIMIT:
            flags.append(f"Answer for '{field}' changed {cnt} times")

    if aad.get("gender") and facts.get("gender") and str(aad["gender"]).lower() != str(facts["gender"]).lower():
        flags.append(f"Spoken gender '{facts['gender']}' differs from Aadhaar '{aad['gender']}'")

    doc_age = age_from_dob(aad.get("dob", "")) if aad.get("dob") else None
    if doc_age is not None and isinstance(facts.get("age"), int) and abs(doc_age - facts["age"]) > 2:
        flags.append(f"Spoken age {facts['age']} differs from Aadhaar age {doc_age}")

    if session.get("doc_mismatches"):
        flags.append("Name/DOB mismatch across documents")

    lv = session.get("liveness")
    if lv and not lv.get("live"):
        flags.append(f"Liveness check failed: {lv.get('reason','')}")

    if same_key_sessions_24h >= SAME_PERSON_LIMIT:
        flags.append(f"Same Aadhaar used in {same_key_sessions_24h} sessions in 24h (possible agent)")

    if session.get("fee_demand_reported"):
        flags.append("Visitor reported a bribe / fee demand")

    return {"status": "review" if flags else "clean", "flags": flags,
            "checked_at": datetime.utcnow().isoformat()}


def refresh(session_id: str) -> dict:
    from models import sessions
    s = sessions.find_one({"session_id": session_id}, {"_id": 0})
    if not s:
        return {"status": "unknown", "flags": []}
    same = 0
    if s.get("user_key"):
        same = sessions.count_documents({
            "user_key": s["user_key"],
            "started_at": {"$gte": datetime.utcnow() - timedelta(hours=24)},
        })
    res = assess(s, same)
    sessions.update_one({"session_id": session_id}, {"$set": {"integrity": res}})
    return res


if __name__ == "__main__":
    t = datetime(2026, 12, 16)
    assert age_from_dob("13/08/2006", t) == 20
    assert age_from_dob("17/12/2006", t) == 19
    assert age_from_dob("bad") is None
    assert assess({"facts": {}})["status"] == "clean"
    s = {"facts": {"gender": "female", "age": 40},
         "docs": {"aadhaar": {"gender": "male", "dob": "13/08/2006"}},
         "injection_attempts": 1, "fact_changes": {"age": 3}}
    r = assess(s, 3)
    assert r["status"] == "review" and len(r["flags"]) == 5, r
    print("integrity ok")
