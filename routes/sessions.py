"""Session lifecycle: start, chat (text), end → slip."""
from flask import Blueprint, request, jsonify
from datetime import datetime, timedelta
import uuid

from models import sessions, schemes as schemes_col
from services import claude_service, rules_engine, slip_generator, tts
from config import SESSION_TTL

bp = Blueprint("sessions", __name__, url_prefix="/api/sessions")


def _get_all_schemes() -> list:
    return list(schemes_col.find({}, {"_id": 0}))


# ── Start session ─────────────────────────────────────────────────────────────

@bp.post("/start")
def start_session():
    lang = request.json.get("language", "en-IN") if request.is_json else "en-IN"
    session_id = str(uuid.uuid4())

    doc = {
        "session_id":   session_id,
        "language":     lang,
        "started_at":   datetime.utcnow(),
        "last_active":  datetime.utcnow(),
        "conversation": [],
        "facts":        {},
        "slip":         None,
        "done":         False,
    }
    sessions.insert_one(doc)

    # Opening question from Claude
    result = claude_service.extract_and_respond(
        [{"role": "user", "content": "(session started — greet and ask first question)"}],
        language=lang,
    )
    opening = result.get("next_question", "Which state do you live in?")

    sessions.update_one(
        {"session_id": session_id},
        {"$push": {"conversation": {"role": "assistant", "content": opening}}}
    )

    # TTS audio (base64)
    audio = tts.synthesize(opening, lang)
    import base64
    audio_b64 = base64.b64encode(audio).decode() if audio else None

    return jsonify({
        "session_id": session_id,
        "question":   opening,
        "audio_b64":  audio_b64,
    })


# ── Text chat (REST, for testing / UI) ───────────────────────────────────────

@bp.post("/<session_id>/chat")
def chat(session_id: str):
    data    = request.get_json(force=True)
    user_msg = data.get("text", "").strip()
    if not user_msg:
        return jsonify({"error": "text is required"}), 400

    session = sessions.find_one({"session_id": session_id}, {"_id": 0})
    if not session:
        return jsonify({"error": "session not found"}), 404
    if session.get("done"):
        return jsonify({"error": "session already ended"}), 400

    lang = session.get("language", "en-IN")
    conv = session.get("conversation", [])
    conv.append({"role": "user", "content": user_msg})

    result = claude_service.extract_and_respond(conv, language=lang)

    new_facts = {**session.get("facts", {}), **result.get("facts", {})}
    reply     = result.get("next_question", "")
    done      = result.get("done", False)

    conv.append({"role": "assistant", "content": reply})
    sessions.update_one(
        {"session_id": session_id},
        {"$set": {
            "conversation": conv,
            "facts":        new_facts,
            "last_active":  datetime.utcnow(),
        }}
    )

    audio = tts.synthesize(reply, lang) if reply else None
    import base64
    audio_b64 = base64.b64encode(audio).decode() if audio else None

    response = {"reply": reply, "audio_b64": audio_b64, "done": done, "facts": new_facts}

    if done:
        slip_data = _generate_slip(session_id, new_facts, lang)
        response["slip"] = slip_data

    return jsonify(response)


# ── End session explicitly ────────────────────────────────────────────────────

@bp.post("/<session_id>/end")
def end_session(session_id: str):
    session = sessions.find_one({"session_id": session_id}, {"_id": 0})
    if not session:
        return jsonify({"error": "session not found"}), 404

    facts = session.get("facts", {})
    lang  = session.get("language", "en-IN")
    slip  = _generate_slip(session_id, facts, lang)
    return jsonify({"slip": slip})


# ── Get slip ──────────────────────────────────────────────────────────────────

@bp.get("/<session_id>/slip")
def get_slip(session_id: str):
    session = sessions.find_one({"session_id": session_id}, {"_id": 0})
    if not session:
        return jsonify({"error": "session not found"}), 404
    if not session.get("slip"):
        return jsonify({"error": "slip not generated yet"}), 404
    return jsonify(session["slip"])


# ── Get session ───────────────────────────────────────────────────────────────

@bp.get("/<session_id>")
def get_session(session_id: str):
    session = sessions.find_one({"session_id": session_id}, {"_id": 0})
    if not session:
        return jsonify({"error": "not found"}), 404
    # Strip internal Mongo fields
    session.pop("_id", None)
    return jsonify(session)


# ── List sessions (admin) ─────────────────────────────────────────────────────

@bp.get("/")
def list_sessions():
    limit  = int(request.args.get("limit", 20))
    cursor = sessions.find({}, {"_id": 0, "conversation": 0}).sort("started_at", -1).limit(limit)
    return jsonify(list(cursor))


# ── Internal helper ───────────────────────────────────────────────────────────

def _generate_slip(session_id: str, facts: dict, lang: str) -> dict:
    all_schemes    = _get_all_schemes()
    scheme_results = rules_engine.evaluate_all(all_schemes, facts)

    session        = sessions.find_one({"session_id": session_id}, {"_id": 0})
    doc_mismatches = session.get("doc_mismatches", [])

    slip = slip_generator.generate(
        session={"language": lang},
        scheme_results=scheme_results,
        doc_mismatches=doc_mismatches,
    )

    sessions.update_one(
        {"session_id": session_id},
        {"$set": {"slip": slip, "done": True, "ended_at": datetime.utcnow()}}
    )

    # Log anonymous analytics
    from models import analytics
    analytics.insert_one({
        "ts":              datetime.utcnow(),
        "language":        lang,
        "schemes_matched": len(scheme_results),
        "schemes_likely":  len([r for r in scheme_results if r["result"] == "likely"]),
        "blocking_issues": [m["field"] for m in doc_mismatches],
    })

    return slip
