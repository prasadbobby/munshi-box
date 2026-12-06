"""Scheme database CRUD + offline export for SD card."""
from flask import Blueprint, request, jsonify
from datetime import datetime
from bson import ObjectId

from models import schemes as schemes_col

bp = Blueprint("schemes", __name__, url_prefix="/api/schemes")


def _clean(doc: dict) -> dict:
    doc.pop("_id", None)
    return doc


@bp.get("/")
def list_schemes():
    state = request.args.get("state")
    query = {"state": {"$in": [state, "all"]}} if state else {}
    return jsonify([_clean(s) for s in schemes_col.find(query, {"_id": 0})])


@bp.get("/<scheme_id>")
def get_scheme(scheme_id: str):
    s = schemes_col.find_one({"id": scheme_id}, {"_id": 0})
    if not s:
        return jsonify({"error": "not found"}), 404
    return jsonify(s)


@bp.post("/")
def create_scheme():
    data = request.get_json(force=True)
    if not data.get("id") or not data.get("conditions"):
        return jsonify({"error": "id and conditions required"}), 400
    if schemes_col.find_one({"id": data["id"]}):
        return jsonify({"error": "scheme id already exists"}), 409
    data.setdefault("last_verified", datetime.utcnow().date().isoformat())
    schemes_col.insert_one(data)
    data.pop("_id", None)
    return jsonify(data), 201


@bp.put("/<scheme_id>")
def update_scheme(scheme_id: str):
    data = request.get_json(force=True)
    data.pop("id", None)
    result = schemes_col.update_one({"id": scheme_id}, {"$set": data})
    if result.matched_count == 0:
        return jsonify({"error": "not found"}), 404
    return jsonify(schemes_col.find_one({"id": scheme_id}, {"_id": 0}))


@bp.delete("/<scheme_id>")
def delete_scheme(scheme_id: str):
    result = schemes_col.delete_one({"id": scheme_id})
    if result.deleted_count == 0:
        return jsonify({"error": "not found"}), 404
    return jsonify({"deleted": scheme_id})


# ── Offline export for SD card ────────────────────────────────────────────────

@bp.get("/offline/export")
def offline_export():
    """
    Returns minimal JSON for SD card — just id, conditions, documents, name.
    ESP32-S3 evaluates these against button/keypad answers in offline mode.
    """
    schemes = list(schemes_col.find({}, {"_id": 0,
        "id": 1, "name": 1, "name_hi": 1, "name_te": 1,
        "conditions": 1, "documents": 1, "apply_at": 1, "last_verified": 1
    }))
    return jsonify({"version": datetime.utcnow().isoformat(), "schemes": schemes})


# ── Seed from JSON file ───────────────────────────────────────────────────────

@bp.post("/seed")
def seed_schemes():
    """Load initial schemes from data/schemes.json + schemes_ap_telangana.json."""
    import json, os
    base  = os.path.join(os.path.dirname(__file__), "..", "data")
    files = ["schemes.json", "schemes_ap_telangana.json"]
    all_data = []
    for fname in files:
        with open(os.path.join(base, fname)) as f:
            all_data.extend(json.load(f))
    inserted = 0
    for s in all_data:
        if not schemes_col.find_one({"id": s["id"]}):
            schemes_col.insert_one(s)
            inserted += 1
    return jsonify({"seeded": inserted, "total": len(all_data), "skipped": len(all_data) - inserted})
