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
    return jsonify(list(grievances.find(q, {"_id": 0}).sort("created_at", -1).limit(limit)))


@bp.get("/<ticket>")
def get_one(ticket: str):
    g = grievances.find_one({"ticket": ticket.upper()}, {"_id": 0})
    return (jsonify(g), 200) if g else (jsonify({"error": "not found"}), 404)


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
    return jsonify(grievances.find_one({"ticket": ticket.upper()}, {"_id": 0}))
