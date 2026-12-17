"""Voice grievance → structured ticket. Claude structures it; nothing is decided here."""
import json, random, string, threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import anthropic
from config import ANTHROPIC_KEY
from models import grievances, sessions
from services import routing

LANG_NAMES = {"en-IN": "English", "hi-IN": "Hindi", "te-IN": "Telugu", "ta-IN": "Tamil", "kn-IN": "Kannada", "mr-IN": "Marathi"}

_client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)

ISSUE_TYPES = ["payment_not_received", "application_pending", "application_rejected",
               "bribe_demand", "document_problem", "other"]

_PROMPT = """A rural welfare-kiosk visitor said this (may be in any Indian language):
\"\"\"{text}\"\"\"

Structure it as a grievance. Reply with ONLY this JSON:
{{"scheme": "<scheme name in English or null>",
  "issue_type": "<one of {types}>",
  "months_pending": <integer or null>,
  "summary_en": "<one short English sentence>",
  "bribe_demanded": <true if anyone asked for money/a bribe, else false>}}
If there is a bribe AND another problem, issue_type is the other problem (the bribe gets its own ticket)."""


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


def _state(session_id: str | None) -> str | None:
    if not session_id:
        return None
    s = sessions.find_one({"session_id": session_id}, {"_id": 0, "facts.state": 1}) or {}
    return (s.get("facts") or {}).get("state")


def ensure_routing(g: dict) -> dict:
    """Tickets filed before routing existed get routed on first read."""
    if not g.get("routing"):
        g["routing"] = routing.route(g.get("issue_type", "other"), _state(g.get("session_id")), g.get("scheme"))
        grievances.update_one({"ticket": g["ticket"]}, {"$set": {"routing": g["routing"]}})
    return g


def view(g: dict) -> dict:
    """Ticket as the public/officer API returns it: stored fields + live office/escalation."""
    g = ensure_routing(g)
    return {**{k: v for k, v in g.items() if k not in ("routing", "petition")}, "route": routing.status_view(g)}


def file(text: str, session_id: str | None = None, language: str = "en-IN", extra: dict | None = None) -> dict:
    pre = extra and "issue_type" in extra and "summary_en" in extra   # caller already knows: skip the Claude call
    d = {"scheme": None, "months_pending": None, **(extra if pre else {**classify(text), **(extra or {})})}
    state, appeal_to = d.pop("state", None) or _state(session_id), d.pop("appeal_to", None)
    r = routing.route(d["issue_type"], state, d.get("scheme"))
    if appeal_to and d["issue_type"] != "bribe_demand":
        r["chain"] = routing.start_at(r["chain"], appeal_to)
    doc = {
        "ticket":     _ticket(),
        "session_id": session_id,
        "language":   language,
        "text":       text,
        **d,
        "routing":    r,
        "status":     "open",
        "created_at": datetime.utcnow(),
        "updated_at": datetime.utcnow(),
    }
    grievances.insert_one(doc)
    doc.pop("_id", None)
    if d.pop("bribe_demanded", False) and d["issue_type"] != "bribe_demand" and not extra:
        b = file(text, session_id, language, extra={"issue_type": "bribe_demand", "scheme": d.get("scheme"),
                                                      "summary_en": "Bribe demanded: " + d["summary_en"]})
        doc["related"] = b["ticket"]
        grievances.update_one({"ticket": doc["ticket"]}, {"$set": {"related": b["ticket"]}})
    if session_id:
        upd = {"$push": {"grievances": doc["ticket"]}}
        if d["issue_type"] == "bribe_demand":
            upd["$set"] = {"fee_demand_reported": True}
        sessions.update_one({"session_id": session_id}, upd)
    return doc


def _ask(content, max_tokens=1500) -> dict:
    resp = _client.messages.create(model="claude-sonnet-4-6", max_tokens=max_tokens,
                                   messages=[{"role": "user", "content": content}])
    raw = resp.content[0].text
    a, b = raw.find("{"), raw.rfind("}")
    return json.loads(raw[a:b + 1])


_PETITION = """Write a formal complaint petition a rural citizen can sign and hand in at a government office in India.
Ticket: {ticket}. Filed: {date}. Addressed to: {office}. Scheme: {scheme}. Problem type: {issue}.
What the citizen said: <<{text}>>
Officer summary: {summary}
{letter}Rules: polite, firm, factual; cite the ticket number; if the problem type is application_rejected, write it as an
APPEAL against the rejection that answers the printed reason and asks for re-verification, listing proof to enclose; ask for action within {sla} days; mention that if unresolved it
will be escalated to {next_office}. No invented facts, names, amounts or dates: leave "________" blanks for name,
village, application number and signature. Plain text, no markdown.
Keep it under 230 words. Write it in {lang_name} only, plain text."""


_petition_locks: dict = defaultdict(threading.Lock)   # ponytail: per-process; fine for one kiosk server


def petition(g: dict) -> dict:
    """Printable petition (English + the family's language), cached on the ticket.
    A click while the background writer is busy waits for it instead of writing a second copy."""
    with _petition_locks[g["ticket"]]:
        g = ensure_routing(grievances.find_one({"ticket": g["ticket"]}, {"_id": 0}) or g)
        if g.get("petition"):
            return g["petition"]
        return _write_petition(g)


def _write_petition(g: dict) -> dict:
    v = routing.status_view(g)
    chain = v["chain"]
    nxt = chain[min(v["level"] + 1, len(chain) - 1)] if v["level"] + 1 < len(chain) else "the District Collector"
    lang_name = LANG_NAMES.get(g.get("language", "en-IN"), "English")
    dec = g.get("decode")
    fields = dict(ticket=g["ticket"], date=g["created_at"].strftime("%d %b %Y"), office=v["office"],
                  scheme=g.get("scheme") or "not stated", issue=g.get("issue_type"), text=g.get("text", ""),
                  summary=g.get("summary_en", ""), sla=v["sla_days"], next_office=nxt,
                  letter=(f"The official letter said: status {dec.get('status')}, reason: {dec.get('reason_as_written')}, "
                          f"application number: {dec.get('application_number')}. Documents that would help: "
                          f"{', '.join(dec.get('documents_needed') or []) or 'not stated'}.\n") if dec else "")

    def write(lang):
        r = _client.messages.create(model="claude-sonnet-4-6", max_tokens=2500,
                                    messages=[{"role": "user", "content": _PETITION.format(**fields, lang_name=lang)}])
        return r.content[0].text.strip()

    langs = ["English"] + ([lang_name] if lang_name != "English" else [])
    with ThreadPoolExecutor(2) as ex:
        texts = list(ex.map(write, langs))
    out = {"office": v["office"], "en": texts[0], "local": texts[1] if len(texts) > 1 else "", "lang_name": lang_name}
    grievances.update_one({"ticket": g["ticket"]}, {"$set": {"petition": out}})
    return out


_DECODE = """This is a photo of a letter, notice or SMS screenshot about an Indian welfare scheme application
(a rejection, a pending notice, or a payment status). Read it carefully. The family speaks {lang_name} and may not read.
Reply ONLY JSON:
{{"is_welfare_letter": true/false,
  "scheme": "<scheme name in English or null>",
  "status": "rejected" | "pending" | "approved" | "unclear",
  "reason_as_written": "<the reason exactly as printed, or null>",
  "application_number": "<if printed, else null>",
  "explain": "<2-3 short sentences in {lang_name}, spoken to the family: what the letter says and why, no jargon>",
  "fixable": true/false,
  "steps": ["<short step in {lang_name}>", ...],   // what to do next, max 4, concrete (which document, which office)
  "documents_needed": ["<document in English>", ...],
  "state": "<Indian state the letter is from, in English, or null>",
  "appeal_to": "<the office the letter says to appeal to, in English, or null>"}}
If it is not a welfare letter, set is_welfare_letter false and explain (in {lang_name}) what you see instead."""


def _safe_petition(ticket: str):
    try:
        petition(grievances.find_one({"ticket": ticket}, {"_id": 0}))
    except Exception as e:
        print(f"[petition] background write failed: {e}", flush=True)


def decode_letter(image_bytes: bytes, language: str = "en-IN", session_id: str | None = None) -> dict:
    """Rejection decoder: read the letter, explain it, draft the appeal, and file a routed ticket."""
    from services.ocr_service import _resize_if_needed
    import base64
    img, media = _resize_if_needed(image_bytes)
    lang_name = LANG_NAMES.get(language, "English")
    d = _ask([{"type": "image", "source": {"type": "base64", "media_type": media,
                                           "data": base64.standard_b64encode(img).decode()}},
              {"type": "text", "text": _DECODE.format(lang_name=lang_name)}], max_tokens=2000)
    if not d.get("is_welfare_letter") or d.get("status") == "approved":
        return {"decode": d, "ticket": None}
    issue = "application_rejected" if d.get("status") == "rejected" else "application_pending"
    text = f"[letter] {d.get('scheme') or 'Scheme'}: {d.get('reason_as_written') or d.get('status')}"
    g = file(text, session_id=session_id, language=language,
             extra={"issue_type": issue, "scheme": d.get("scheme"), "state": d.get("state"), "appeal_to": d.get("appeal_to"),
                    "summary_en": f"Letter says {d.get('status')}: {d.get('reason_as_written') or 'no reason printed'}"
                                  + (f" (application {d['application_number']})" if d.get("application_number") else "")})
    office = routing.status_view(g)["office"]
    grievances.update_one({"ticket": g["ticket"]}, {"$set": {"decode": d}})
    # Write the appeal now, in the background, so "Print appeal" is usually instant.
    threading.Thread(target=lambda: _safe_petition(g["ticket"]), daemon=True).start()
    return {"decode": d, "ticket": g["ticket"], "office": office}
