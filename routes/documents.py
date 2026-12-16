"""Document upload → Claude Vision OCR → mismatch check → attach to session."""
import base64
from flask import Blueprint, request, jsonify
from models import sessions
from services.ocr_service import extract_fields_vision, check_documents

bp = Blueprint("documents", __name__, url_prefix="/api/documents")

VALID_TYPES = ("aadhaar", "bank_passbook", "ration_card", "pan_card")


# ── Single-doc scan (ESP32-friendly) ─────────────────────────────────────────

@bp.post("/<session_id>/scan")
def scan_doc(session_id: str):
    """
    ESP32 sends one document at a time.

    JSON body:   {"doc_type": "aadhaar", "image_b64": "<base64>"}
    Multipart:   doc_type=aadhaar  +  file field 'image'

    Stores extracted fields in session.docs.<doc_type>.
    If both aadhaar + bank_passbook are now present, runs mismatch check automatically.
    """
    try:
        session = sessions.find_one({"session_id": session_id})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"error": f"db error: {e}"}), 500
    if not session:
        return jsonify({"error": "session not found"}), 404

    # Accept JSON (base64) or multipart (file upload)
    if request.is_json:
        data     = request.get_json(force=True)
        doc_type = data.get("doc_type", "aadhaar")
        b64      = data.get("image_b64", "")
        try:
            img_bytes = base64.b64decode(b64)
        except Exception:
            return jsonify({"error": "invalid base64 in image_b64"}), 400
    else:
        doc_type  = request.form.get("doc_type", "aadhaar")
        img_file  = request.files.get("image")
        if not img_file:
            return jsonify({"error": "image file required"}), 400
        img_bytes = img_file.read()

    if doc_type not in VALID_TYPES:
        return jsonify({"error": f"doc_type must be one of {VALID_TYPES}"}), 400
    if not img_bytes:
        return jsonify({"error": "empty image"}), 400

    # Claude Vision extraction
    try:
        fields = extract_fields_vision(img_bytes, doc_type)
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"error": f"OCR failed: {e}"}), 500

    # Store in session.docs
    sessions.update_one(
        {"session_id": session_id},
        {"$set": {f"docs.{doc_type}": fields}}
    )

    updated = sessions.find_one({"session_id": session_id})
    docs    = updated.get("docs", {})
    mismatches = _compare_stored_docs(docs) if len(docs) >= 2 else []
    sessions.update_one({"session_id": session_id}, {"$set": {"doc_mismatches": mismatches}})

    returning = None
    if doc_type == "aadhaar":
        returning = _apply_aadhaar(session_id, updated, fields)

    from services import integrity
    return jsonify({
        "doc_type":       doc_type,
        "extracted":      fields,
        "docs_present":   list(docs.keys()),
        "mismatches":     mismatches,
        "mismatch_count": len(mismatches),
        "returning_user": returning,
        "integrity":      integrity.refresh(session_id),
    })


def _apply_aadhaar(session_id: str, session: dict, fields: dict) -> dict | None:
    """Fill age/gender from Aadhaar when not yet spoken, and detect a returning visitor."""
    from routes.sessions import user_key, previous_visit
    from services import integrity

    facts = dict(session.get("facts", {}))
    added = {}
    age = integrity.age_from_dob(fields.get("dob", "")) if fields.get("dob") else None
    if age is not None and "age" not in facts:
        added["age"] = age
    g = str(fields.get("gender") or "").lower()
    if g in ("male", "female", "other") and "gender" not in facts:
        added["gender"] = g

    key = user_key(fields.get("aadhaar_last4"), fields.get("dob"))
    prev = previous_visit(key, exclude_sid=session_id) if key else None
    prior = {}
    if prev:
        prior = {k: v for k, v in (prev.get("facts") or {}).items() if k not in facts and k not in added}

    upd = {"facts": {**prior, **facts, **added}}
    if key:
        upd["user_key"] = key
    if prev:
        upd["returning_from"] = prev["session_id"]
    sessions.update_one({"session_id": session_id}, {"$set": upd})

    if not prev:
        return {"returning": False, "filled_from_aadhaar": added}
    return {
        "returning": True,
        "filled_from_aadhaar": added,
        "restored_facts": prior,
        "last_visit": prev["started_at"].isoformat() if prev.get("started_at") else None,
        "previous_family_code": (prev.get("slip") or {}).get("family_code"),
    }


# ── Multi-doc check (original, still works) ───────────────────────────────────

@bp.post("/<session_id>/check")
def check_docs(session_id: str):
    """
    Accepts multipart form with files:
      aadhaar=<image>  bank_passbook=<image>  ration_card=<image>
    At least 2 required.
    """
    session = sessions.find_one({"session_id": session_id})
    if not session:
        return jsonify({"error": "session not found"}), 404

    doc_images = {}
    for dt in VALID_TYPES:
        f = request.files.get(dt)
        if f:
            doc_images[dt] = f.read()

    if len(doc_images) < 2:
        return jsonify({"error": "Upload at least 2 documents to compare"}), 400

    mismatches = check_documents(doc_images)

    sessions.update_one(
        {"session_id": session_id},
        {"$set": {"doc_mismatches": mismatches}}
    )
    return jsonify({
        "docs_checked":   list(doc_images.keys()),
        "mismatches":     mismatches,
        "mismatch_count": len(mismatches),
    })


# ── Get stored mismatches ─────────────────────────────────────────────────────

@bp.get("/<session_id>/mismatches")
def get_mismatches(session_id: str):
    session = sessions.find_one({"session_id": session_id}, {"_id": 0, "doc_mismatches": 1})
    if not session:
        return jsonify({"error": "not found"}), 404
    return jsonify(session.get("doc_mismatches", []))


@bp.get("/<session_id>/docs")
def get_docs(session_id: str):
    """Return extracted fields from all scanned docs (no raw images)."""
    session = sessions.find_one({"session_id": session_id}, {"_id": 0, "docs": 1})
    if not session:
        return jsonify({"error": "not found"}), 404
    return jsonify(session.get("docs", {}))


# ── Internal ──────────────────────────────────────────────────────────────────

def _compare_stored_docs(docs: dict) -> list:
    """Compare extracted fields that are already stored (no image needed)."""
    from services.ocr_service import compare_names
    mismatches = []
    doc_types  = list(docs.keys())

    for i in range(len(doc_types)):
        for j in range(i + 1, len(doc_types)):
            d1, d2 = doc_types[i], doc_types[j]
            f1, f2 = docs[d1], docs[d2]

            if "name" in f1 and "name" in f2:
                result = compare_names(f1["name"], f2["name"])
                if not result["match"]:
                    mismatches.append({
                        "doc1": d1, "doc2": d2, "field": "Name",
                        "value1": f1["name"], "value2": f2["name"],
                        "issue": result["issue"], "score": result["score"],
                    })

            if "dob" in f1 and "dob" in f2 and f1["dob"] != f2["dob"]:
                mismatches.append({
                    "doc1": d1, "doc2": d2, "field": "Date of birth",
                    "value1": f1["dob"], "value2": f2["dob"],
                    "issue": f"DOB differs: {f1['dob']} vs {f2['dob']}.", "score": 0,
                })

    return mismatches
