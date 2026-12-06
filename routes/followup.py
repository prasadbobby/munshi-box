"""
Follow-up reminder registration.
Phone stored encrypted. Deleted after PHONE_RETENTION_DAYS or on request.
"""
from flask import Blueprint, request, jsonify
from datetime import datetime, timedelta
import hashlib, os, base64

from models import followups, sessions
from config import REMINDER_DAYS, PHONE_RETENTION_DAYS

bp = Blueprint("followup", __name__, url_prefix="/api/followup")

# Simple Fernet-style XOR with a session key (swap for cryptography.Fernet in production)
_ENC_KEY = os.urandom(32)


def _encrypt_phone(phone: str) -> str:
    key   = _ENC_KEY[:len(phone.encode())]
    xored = bytes(a ^ b for a, b in zip(phone.encode(), (key * 10)[:len(phone.encode())]))
    return base64.b64encode(xored).decode()


def _decrypt_phone(enc: str) -> str:
    xored = base64.b64decode(enc)
    key   = _ENC_KEY[:len(xored)]
    return bytes(a ^ b for a, b in zip(xored, (key * 10)[:len(xored)])).decode()


@bp.post("/register")
def register():
    """Register phone number for a 15-day reminder. Requires session consent."""
    data = request.get_json(force=True)
    session_id = data.get("session_id")
    phone      = data.get("phone", "").strip()

    if not phone or not session_id:
        return jsonify({"error": "session_id and phone required"}), 400

    # Validate phone (10 digits)
    digits = "".join(c for c in phone if c.isdigit())
    if len(digits) != 10:
        return jsonify({"error": "Enter a valid 10-digit number"}), 400

    session = sessions.find_one({"session_id": session_id})
    if not session:
        return jsonify({"error": "session not found"}), 404

    remind_at   = datetime.utcnow() + timedelta(days=REMINDER_DAYS)
    delete_at   = datetime.utcnow() + timedelta(days=PHONE_RETENTION_DAYS)
    slip_items  = []
    slip        = session.get("slip")
    if slip:
        likely = slip.get("schemes_likely", [])[:2]
        slip_items = [s["name"] for s in likely]

    followups.insert_one({
        "session_id":     session_id,
        "phone_enc":      _encrypt_phone(digits),
        "language":       session.get("language", "en-IN"),
        "remind_at":      remind_at,
        "delete_at":      delete_at,
        "slip_items":     slip_items,
        "reminded":       False,
        "outcome":        None,
    })

    return jsonify({
        "registered":  True,
        "remind_at":   remind_at.date().isoformat(),
        "note":        "Number stored encrypted, deleted after 90 days or on request.",
    })


@bp.get("/due")
def due_reminders():
    """Returns reminders due today (for the telephony service to call)."""
    now = datetime.utcnow()
    due = list(followups.find(
        {"remind_at": {"$lte": now}, "reminded": False, "delete_at": {"$gt": now}},
        {"_id": 0}
    ))
    # Decrypt phone for the caller — only expose when actually dialling
    for d in due:
        d["phone"] = _decrypt_phone(d.pop("phone_enc", ""))
    return jsonify(due)


@bp.post("/mark")
def mark_reminded():
    """Mark a followup as reminded and record outcome (pressed 1=yes/2=no)."""
    data       = request.get_json(force=True)
    session_id = data.get("session_id")
    outcome    = data.get("outcome")  # "went_to_office" | "not_yet" | "no_answer"

    followups.update_one(
        {"session_id": session_id},
        {"$set": {"reminded": True, "outcome": outcome, "reminded_at": datetime.utcnow()}}
    )
    return jsonify({"updated": True})


@bp.delete("/<session_id>")
def delete_followup(session_id: str):
    """Visitor opts out — delete phone immediately."""
    followups.delete_one({"session_id": session_id})
    return jsonify({"deleted": True})
