"""Document upload → OCR → mismatch check → attach to session."""
from flask import Blueprint, request, jsonify
from models import sessions
from services.ocr_service import check_documents

bp = Blueprint("documents", __name__, url_prefix="/api/documents")


@bp.post("/<session_id>/check")
def check_docs(session_id: str):
    """
    Accepts multipart form with files:
      aadhaar=<image_file>
      ration_card=<image_file>
      bank_passbook=<image_file>   (optional)

    Returns list of mismatches and updates session.
    """
    session = sessions.find_one({"session_id": session_id})
    if not session:
        return jsonify({"error": "session not found"}), 404

    doc_images = {}
    for doc_type in ("aadhaar", "ration_card", "bank_passbook"):
        f = request.files.get(doc_type)
        if f:
            doc_images[doc_type] = f.read()

    if len(doc_images) < 2:
        return jsonify({"error": "Upload at least 2 documents to compare"}), 400

    mismatches = check_documents(doc_images)

    sessions.update_one(
        {"session_id": session_id},
        {"$set": {"doc_mismatches": mismatches}}
    )

    return jsonify({
        "docs_checked":    list(doc_images.keys()),
        "mismatches":      mismatches,
        "mismatch_count":  len(mismatches),
    })


@bp.get("/<session_id>/mismatches")
def get_mismatches(session_id: str):
    session = sessions.find_one({"session_id": session_id}, {"_id": 0, "doc_mismatches": 1})
    if not session:
        return jsonify({"error": "not found"}), 404
    return jsonify(session.get("doc_mismatches", []))
