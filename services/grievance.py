"""Voice grievance → structured ticket. Claude structures it; nothing is decided here."""
import json, random, string
from datetime import datetime
import anthropic
from config import ANTHROPIC_KEY
from models import grievances, sessions

_client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)

ISSUE_TYPES = ["payment_not_received", "application_pending", "application_rejected",
               "bribe_demand", "document_problem", "other"]

_PROMPT = """A rural welfare-kiosk visitor said this (may be in any Indian language):
\"\"\"{text}\"\"\"

Structure it as a grievance. Reply with ONLY this JSON:
{{"scheme": "<scheme name in English or null>",
  "issue_type": "<one of {types}>",
  "months_pending": <integer or null>,
  "summary_en": "<one short English sentence>"}}"""


def _ticket() -> str:
    return "GRV-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))


def classify(text: str) -> dict:
    resp = _client.messages.create(
        model="claude-sonnet-4-6", max_tokens=300,
        messages=[{"role": "user", "content": _PROMPT.format(text=text, types=", ".join(ISSUE_TYPES))}],
    )
    raw = resp.content[0].text.strip()
    start, end = raw.find("{"), raw.rfind("}")
    try:
        d = json.loads(raw[start:end + 1])
    except (ValueError, json.JSONDecodeError):
        d = {}
    if d.get("issue_type") not in ISSUE_TYPES:
        d["issue_type"] = "other"
    if not isinstance(d.get("months_pending"), int):
        d["months_pending"] = None
    d.setdefault("scheme", None)
    d["summary_en"] = d.get("summary_en") or text[:200]
    return d


def file(text: str, session_id: str | None = None, language: str = "en-IN") -> dict:
    d = classify(text)
    doc = {
        "ticket":     _ticket(),
        "session_id": session_id,
        "language":   language,
        "text":       text,
        **d,
        "status":     "open",
        "created_at": datetime.utcnow(),
        "updated_at": datetime.utcnow(),
    }
    grievances.insert_one(doc)
    doc.pop("_id", None)
    if session_id:
        upd = {"$push": {"grievances": doc["ticket"]}}
        if d["issue_type"] == "bribe_demand":
            upd["$set"] = {"fee_demand_reported": True}
        sessions.update_one({"session_id": session_id}, upd)
    return doc
