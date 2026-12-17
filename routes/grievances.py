"""Grievance tickets: file by text/voice transcript, list, track, update status."""
from datetime import datetime
from flask import Blueprint, request, jsonify
from models import grievances
from services import grievance

bp = Blueprint("grievances", __name__, url_prefix="/api/grievances")

STATUSES = ("open", "in_progress", "resolved", "rejected")


@bp.post("/")
def create():
    data = request.get_json(silent=True) or {}
    text = str(data.get("text", "")).strip()
    if not text:
        return jsonify({"error": "text is required"}), 400
    g = grievance.file(text, session_id=data.get("session_id"), language=data.get("language", "en-IN"))
    return jsonify(g), 201


@bp.get("/")
def list_all():
    q = {}
    if request.args.get("status"):
        q["status"] = request.args["status"]
    if request.args.get("issue_type"):
        q["issue_type"] = request.args["issue_type"]
    limit = int(request.args.get("limit", 50))
    return jsonify([grievance.view(g) for g in grievances.find(q, {"_id": 0}).sort("created_at", -1).limit(limit)])


@bp.get("/<ticket>")
def get_one(ticket: str):
    g = grievances.find_one({"ticket": ticket.upper()}, {"_id": 0})
    return (jsonify(grievance.view(g)), 200) if g else (jsonify({"error": "not found"}), 404)


@bp.get("/<ticket>/petition")
def get_petition(ticket: str):
    g = grievances.find_one({"ticket": ticket.upper()}, {"_id": 0})
    if not g:
        return jsonify({"error": "not found"}), 404
    try:
        return jsonify(grievance.petition(g))
    except Exception as e:
        print(f"[petition] failed: {e}", flush=True)
        return jsonify({"error": "Could not write the petition right now. Try again."}), 502


@bp.post("/decode")
def decode():
    """Rejection decoder: photo of a letter -> plain explanation, next steps, appeal, routed ticket."""
    f = request.files.get("image")
    if not f:
        return jsonify({"error": "image is required"}), 400
    data = f.read()
    if len(data) > 10 * 1024 * 1024:
        return jsonify({"error": "image too large (max 10 MB)"}), 413
    lang = request.form.get("language", "en-IN")
    try:
        out = grievance.decode_letter(data, language=lang, session_id=request.form.get("session_id") or None)
    except Exception as e:
        print(f"[decode] failed: {e}", flush=True)
        return jsonify({"error": "Could not read that letter. Try a clearer, flat photo."}), 502
    expl = (out["decode"] or {}).get("explain")
    if expl:
        from services import tts
        import base64
        wav = tts.synthesize(expl, lang)
        out["audio_b64"] = base64.b64encode(wav).decode() if wav else None
    return jsonify(out)


@bp.patch("/<ticket>")
def update(ticket: str):
    data = request.get_json(silent=True) or {}
    status = data.get("status")
    if status not in STATUSES:
        return jsonify({"error": f"status must be one of {STATUSES}"}), 400
    upd = {"status": status, "updated_at": datetime.utcnow()}
    if data.get("note"):
        upd["note"] = str(data["note"])[:500]
    r = grievances.update_one({"ticket": ticket.upper()}, {"$set": upd})
    if r.matched_count == 0:
        return jsonify({"error": "not found"}), 404
    return jsonify(grievance.view(grievances.find_one({"ticket": ticket.upper()}, {"_id": 0})))
