"""Session lifecycle: start, chat (text), end → slip, plus resume / schemes / whatsapp / liveness / integrity."""
from flask import Blueprint, request, jsonify
from datetime import datetime
import base64, hashlib, uuid

from models import sessions, schemes as schemes_col
from services import (claude_service, rules_engine, slip_generator, tts, stt, guardrails,
                      grievance, whatsapp, liveness, integrity, routing)
from config import USER_KEY_SALT

bp = Blueprint("sessions", __name__, url_prefix="/api/sessions")

OPENING_PROMPT = "(session started — greet and ask first question)"
FALLBACK_REPEAT = {
    "en-IN": "Sorry, could you say that again?",
    "hi-IN": "माफ़ कीजिए, क्या आप दोबारा बता सकते हैं?",
    "te-IN": "క్షమించండి, మళ్ళీ చెప్పగలరా?",
    "ta-IN": "மன்னிக்கவும், மீண்டும் சொல்ல முடியுமா?",
    "kn-IN": "ಕ್ಷಮಿಸಿ, ಮತ್ತೆ ಹೇಳಬಹುದೇ?",
    "mr-IN": "माफ करा, पुन्हा सांगाल का?",
}


def _get_all_schemes() -> list:
    return list(schemes_col.find({}, {"_id": 0}))


def _b64_audio(text: str, lang: str):
    audio = tts.synthesize(text, lang) if text else None
    return base64.b64encode(audio).decode() if audio else None


def user_key(aadhaar_last4: str, dob: str) -> str | None:
    last4 = "".join(c for c in str(aadhaar_last4 or "") if c.isdigit())[-4:]
    dob = str(dob or "").strip()
    if len(last4) != 4 or integrity.age_from_dob(dob) is None:
        return None
    # ponytail: last4+DOB can collide across a big district; add a phone OTP if that matters
    return hashlib.sha256(f"{USER_KEY_SALT}|{last4}|{dob}".encode()).hexdigest()


def previous_visit(key: str, exclude_sid: str | None = None) -> dict | None:
    q = {"user_key": key, "facts": {"$nin": [{}, None]}}
    if exclude_sid:
        q["session_id"] = {"$ne": exclude_sid}
    return sessions.find_one(q, {"_id": 0, "conversation": 0}, sort=[("started_at", -1)])


# When a fact is corrected, the facts that were answered on top of it are no longer trustworthy.
# They are cleared (unless re-stated in the same turn) so Munshi asks them again.
DEPENDENTS = {
    "marital_status": ["has_school_children", "children_classes", "is_pregnant_or_nursing", "first_or_second_child"],
    "gender": ["is_pregnant_or_nursing", "first_or_second_child"],
    "age": ["marital_status", "has_school_children", "children_classes", "is_pregnant_or_nursing"],
    "has_school_children": ["children_classes"],
    "is_farmer": ["land_acres"],
    "disability": ["disability_pct"],
    "household_bpl": ["has_ration_card"],
}


def merge_facts(old: dict, new: dict) -> dict:
    """old + this turn's facts. null clears a field; a changed field clears its dependents. One level deep."""
    merged = {**old, **new}
    for k, v in new.items():
        if k in old and old[k] not in (None, "") and old[k] != v:
            for dep in DEPENDENTS.get(k, []):
                if dep not in new:
                    merged.pop(dep, None)
    return {k: v for k, v in merged.items() if v is not None}


def _new_session(lang: str, facts: dict | None = None, key: str | None = None, prev: dict | None = None):
    session_id = str(uuid.uuid4())
    facts = facts or {}
    first_user = OPENING_PROMPT
    if prev:
        first_user = ("(returning visitor — greet them warmly as someone who came before, "
                      "then ask the next question that is not already known)")
    sessions.insert_one({
        "session_id": session_id, "language": lang,
        "started_at": datetime.utcnow(), "last_active": datetime.utcnow(),
        "conversation": [], "facts": facts, "slip": None, "done": False,
        "user_key": key, "returning_from": prev["session_id"] if prev else None,
        "injection_attempts": 0, "fact_changes": {},
    })
    result = claude_service.extract_and_respond([{"role": "user", "content": first_user}],
                                                language=lang, known_facts=facts)
    opening = result.get("next_question") or FALLBACK_REPEAT.get(lang, "Which state do you live in?")
    sessions.update_one({"session_id": session_id}, {"$set": {"conversation": [
        {"role": "user", "content": first_user},
        {"role": "assistant", "content": opening},
    ]}})
    return session_id, opening


# ── Start session ─────────────────────────────────────────────────────────────

@bp.post("/start")
def start_session():
    lang = (request.get_json(silent=True) or {}).get("language", "en-IN")
    session_id, opening = _new_session(lang)
    return jsonify({"session_id": session_id, "question": opening,
                    "audio_b64": _b64_audio(opening, lang)})


# ── Speech-to-text for the web kiosk (browser sends 16 kHz mono WAV) ──────────

@bp.post("/transcribe")
def transcribe():
    f = request.files.get("audio")
    if not f:
        return jsonify({"error": "audio file required"}), 400
    wav = f.read()
    if len(wav) < 1000:
        return jsonify({"error": "audio too short"}), 400
    try:
        text, lang = stt.transcribe(wav, request.form.get("language", "unknown"))
    except Exception as e:
        return jsonify({"error": f"speech-to-text failed: {e}"}), 502
    return jsonify({"text": text, "language": lang})


# ── Resume (returning user) ───────────────────────────────────────────────────

@bp.post("/resume")
def resume_session():
    data = request.get_json(silent=True) or {}
    lang = data.get("language", "en-IN")
    key = user_key(data.get("aadhaar_last4"), data.get("dob"))
    if not key:
        return jsonify({"error": "aadhaar_last4 (4 digits) and dob (DD/MM/YYYY) required"}), 400
    prev = previous_visit(key)
    if not prev:
        return jsonify({"returning": False, "error": "no previous visit found"}), 404
    facts = prev.get("facts", {})
    session_id, opening = _new_session(lang, facts=facts, key=key, prev=prev)
    return jsonify({
        "returning": True, "session_id": session_id, "question": opening,
        "audio_b64": _b64_audio(opening, lang),
        "prior_facts": facts,
        "last_visit": prev["started_at"].isoformat() if prev.get("started_at") else None,
        "previous_family_code": (prev.get("slip") or {}).get("family_code"),
    })


# ── Text chat ─────────────────────────────────────────────────────────────────

@bp.post("/<session_id>/chat")
def chat(session_id: str):
    data = request.get_json(silent=True) or {}
    user_msg = str(data.get("text", "")).strip()
    if not user_msg:
        return jsonify({"error": "text is required"}), 400

    session = sessions.find_one({"session_id": session_id}, {"_id": 0})
    if not session:
        return jsonify({"error": "session not found"}), 404
    if session.get("done"):
        return jsonify({"error": "session already ended"}), 400
    lang = session.get("language", "en-IN")

    if guardrails.check_injection(user_msg):
        print(f"[guardrails] injection attempt blocked: {user_msg[:100]!r}", flush=True)
        sessions.update_one({"session_id": session_id}, {"$inc": {"injection_attempts": 1}})
        integ = integrity.refresh(session_id)
        reply = FALLBACK_REPEAT.get(lang, FALLBACK_REPEAT["en-IN"])
        return jsonify({"reply": reply, "audio_b64": None, "done": False,
                        "facts": session.get("facts", {}), "blocked": True, "integrity": integ})

    old_facts = session.get("facts", {})
    conv = session.get("conversation", [])
    conv.append({"role": "user", "content": user_msg})

    result = claude_service.extract_and_respond(conv, language=lang, known_facts=old_facts)

    new_facts = guardrails.sanitize_facts(merge_facts(old_facts, result.get("facts") or {}))
    reply = result.get("next_question", "")
    done = bool(result.get("done", False))

    changes = {f"fact_changes.{k}": 1 for k, v in new_facts.items()
               if k in old_facts and old_facts[k] not in (None, "") and old_facts[k] != v}

    conv.append({"role": "assistant", "content": reply})
    upd = {"$set": {"conversation": conv, "facts": new_facts, "last_active": datetime.utcnow()}}
    if changes:
        upd["$inc"] = changes
    sessions.update_one({"session_id": session_id}, upd)

    response = {"reply": reply, "done": done, "facts": new_facts}

    if result.get("grievance"):
        try:
            g = grievance.file(user_msg, session_id=session_id, language=lang)
            r = routing.status_view(g)
            response["grievance"] = {"ticket": g["ticket"], "issue_type": g["issue_type"],
                                     "scheme": g["scheme"], "summary_en": g["summary_en"],
                                     "office": r.get("office"), "helpline": r.get("helpline"), "sla_days": r.get("sla_days"),
                                     "related": g.get("related")}
        except Exception as e:
            print(f"[grievance] filing failed: {e}", flush=True)

    response["integrity"] = integrity.refresh(session_id)
    response["audio_b64"] = _b64_audio(reply, lang)

    if done:
        response["slip"] = _generate_slip(session_id, new_facts, lang)

    return jsonify(response)


# ── End session explicitly ────────────────────────────────────────────────────

@bp.post("/<session_id>/end")
def end_session(session_id: str):
    session = sessions.find_one({"session_id": session_id}, {"_id": 0})
    if not session:
        return jsonify({"error": "session not found"}), 404
    slip = _generate_slip(session_id, session.get("facts", {}), session.get("language", "en-IN"))
    return jsonify({"slip": slip})


@bp.get("/<session_id>/slip")
def get_slip(session_id: str):
    session = sessions.find_one({"session_id": session_id}, {"_id": 0})
    if not session:
        return jsonify({"error": "session not found"}), 404
    if not session.get("slip"):
        return jsonify({"error": "slip not generated yet"}), 404
    return jsonify(session["slip"])


# ── Scheme matcher report (all schemes with gaps) ────────────────────────────

@bp.get("/<session_id>/schemes")
def scheme_report(session_id: str):
    session = sessions.find_one({"session_id": session_id}, {"_id": 0, "facts": 1})
    if not session:
        return jsonify({"error": "session not found"}), 404
    report = rules_engine.evaluate_report(_get_all_schemes(), session.get("facts", {}))
    return jsonify({
        "likely":         [r for r in report if r["result"] == "likely"],
        "check_at_office": [r for r in report if r["result"] == "check_at_office"],
        "not_eligible":   [r for r in report if r["result"] == "does_not_apply"],
        "monthly_benefit_total": sum(r.get("benefit_amount_monthly") or 0
                                     for r in report if r["result"] == "likely"),
    })


@bp.post("/<session_id>/explain")
def explain_plan(session_id: str):
    """Read the action plan aloud: {steps: [str]} -> {text, audio_b64} in the session language."""
    session = sessions.find_one({"session_id": session_id}, {"_id": 0, "language": 1})
    if not session:
        return jsonify({"error": "session not found"}), 404
    steps = [str(x)[:300] for x in ((request.get_json(silent=True) or {}).get("steps") or [])][:8]
    if not steps:
        return jsonify({"error": "steps required"}), 400
    lang = session.get("language", "en-IN")
    try:
        text = claude_service.spoken_plan(steps, lang)
    except Exception as e:
        return jsonify({"error": f"could not prepare the explanation: {e}"}), 502
    return jsonify({"text": text, "audio_b64": _b64_audio(text, lang)})


# ── WhatsApp slip delivery ────────────────────────────────────────────────────

@bp.post("/<session_id>/whatsapp")
def send_whatsapp(session_id: str):
    session = sessions.find_one({"session_id": session_id}, {"_id": 0})
    if not session:
        return jsonify({"error": "session not found"}), 404
    slip = session.get("slip") or _generate_slip(session_id, session.get("facts", {}),
                                                  session.get("language", "en-IN"))
    phone = (request.get_json(silent=True) or {}).get("phone")
    out = whatsapp.deliver(slip, slip_generator.whatsapp_text(slip), phone)
    if out.get("error"):
        return jsonify(out), 400
    sessions.update_one({"session_id": session_id}, {"$set": {"whatsapp": {
        "sent": out["sent"], "via": out["via"], "at": datetime.utcnow(),
        "phone_last2": (whatsapp.normalize_phone(phone) or "")[-2:] if phone else None,
    }}})
    return jsonify(out)


# ── Liveness ──────────────────────────────────────────────────────────────────

@bp.post("/<session_id>/liveness")
def check_liveness(session_id: str):
    if not sessions.find_one({"session_id": session_id}, {"_id": 1}):
        return jsonify({"error": "session not found"}), 404
    if request.is_json:
        try:
            frames = [base64.b64decode(b) for b in (request.get_json() or {}).get("frames_b64", [])]
        except Exception:
            return jsonify({"error": "invalid base64 in frames_b64"}), 400
    else:
        frames = [f.read() for f in request.files.getlist("frames")]
    frames = [f for f in frames if f]
    if len(frames) < 2:
        return jsonify({"error": "send at least 2 frames"}), 400
    try:
        res = liveness.check(frames)
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"error": f"liveness failed: {e}"}), 500
    res["checked_at"] = datetime.utcnow().isoformat()
    sessions.update_one({"session_id": session_id}, {"$set": {"liveness": res}})
    res["integrity"] = integrity.refresh(session_id)
    return jsonify(res)


# ── Integrity ─────────────────────────────────────────────────────────────────

@bp.get("/<session_id>/integrity")
def get_integrity(session_id: str):
    if not sessions.find_one({"session_id": session_id}, {"_id": 1}):
        return jsonify({"error": "session not found"}), 404
    return jsonify(integrity.refresh(session_id))


# ── Get / list ────────────────────────────────────────────────────────────────

@bp.get("/<session_id>")
def get_session(session_id: str):
    session = sessions.find_one({"session_id": session_id}, {"_id": 0, "user_key": 0})
    if not session:
        return jsonify({"error": "not found"}), 404
    return jsonify(session)


@bp.get("/")
def list_sessions():
    limit = int(request.args.get("limit", 20))
    cursor = sessions.find({}, {"_id": 0, "conversation": 0, "user_key": 0}).sort("started_at", -1).limit(limit)
    return jsonify(list(cursor))


# ── Internal helper ───────────────────────────────────────────────────────────

def _generate_slip(session_id: str, facts: dict, lang: str) -> dict:
    scheme_results = rules_engine.evaluate_all(_get_all_schemes(), facts)
    session = sessions.find_one({"session_id": session_id}, {"_id": 0})
    doc_mismatches = session.get("doc_mismatches", [])
    integ = integrity.refresh(session_id)

    slip = slip_generator.generate(session={"language": lang}, scheme_results=scheme_results,
                                   doc_mismatches=doc_mismatches)
    slip["integrity_status"] = integ["status"]
    slip["grievance_tickets"] = session.get("grievances", [])

    sessions.update_one({"session_id": session_id},
                        {"$set": {"slip": slip, "done": True, "ended_at": datetime.utcnow()}})

    from models import analytics
    analytics.insert_one({
        "ts": datetime.utcnow(), "language": lang,
        "schemes_matched": len(scheme_results),
        "schemes_likely": len([r for r in scheme_results if r["result"] == "likely"]),
        "blocking_issues": [m["field"] for m in doc_mismatches],
        "integrity": integ["status"],
    })
    return slip
