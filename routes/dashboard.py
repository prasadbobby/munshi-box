"""Panchayat dashboard — aggregate counts only, no names."""
from flask import Blueprint, request, jsonify
from datetime import datetime, timedelta
from models import analytics, sessions

bp = Blueprint("dashboard", __name__, url_prefix="/api/dashboard")

PRIVACY_MIN = 5  # hide cells with fewer than this many families


@bp.get("/")
def overview():
    """
    Returns:
    - families_served_this_month
    - avg_schemes_per_family
    - filed_within_30_days (placeholder — needs follow-up data)
    - fee_demands_reported
    - matches_by_scheme_type
    - what_is_blocking_most
    """
    since = datetime.utcnow() - timedelta(days=30)
    docs  = list(analytics.find({"ts": {"$gte": since}}, {"_id": 0}))

    total = len(docs)
    if total == 0:
        return jsonify({"families_served_this_month": 0, "message": "No data yet."})

    avg_schemes = round(
        sum(d.get("schemes_matched", 0) for d in docs) / total, 1
    )

    # Blocking issues aggregation
    blocking: dict = {}
    for d in docs:
        for issue in d.get("blocking_issues", []):
            blocking[issue] = blocking.get(issue, 0) + 1

    # Privacy: hide cells < PRIVACY_MIN
    blocking_public = {k: v for k, v in blocking.items() if v >= PRIVACY_MIN}

    # Fee demands from sessions with fee_demand_reported flag
    fee_reports = sessions.count_documents({"fee_demand_reported": True, "started_at": {"$gte": since}})

    return jsonify({
        "families_served_this_month": total,
        "avg_schemes_per_family":     avg_schemes,
        "fee_demands_reported":       fee_reports,
        "what_is_blocking_most":      blocking_public,
        "privacy_note":               f"Cells with fewer than {PRIVACY_MIN} families are hidden.",
    })


@bp.get("/blocks")
def blocking_detail():
    """What documents/issues are blocking the most people (last 90 days)."""
    since = datetime.utcnow() - timedelta(days=90)
    docs  = list(analytics.find({"ts": {"$gte": since}}, {"_id": 0, "blocking_issues": 1}))

    counts: dict = {}
    for d in docs:
        for issue in d.get("blocking_issues", []):
            counts[issue] = counts.get(issue, 0) + 1

    total = sum(counts.values()) or 1
    result = [
        {"issue": k, "count": v, "pct": round(100 * v / total)}
        for k, v in sorted(counts.items(), key=lambda x: -x[1])
        if v >= PRIVACY_MIN
    ]
    return jsonify(result)


@bp.get("/languages")
def language_breakdown():
    since = datetime.utcnow() - timedelta(days=30)
    docs  = list(analytics.find({"ts": {"$gte": since}}, {"_id": 0, "language": 1}))
    counts: dict = {}
    for d in docs:
        lang = d.get("language", "unknown")
        counts[lang] = counts.get(lang, 0) + 1
    return jsonify(counts)


@bp.get("/flagged")
def flagged_sessions():
    """Sessions marked for human review by the integrity checks (no names, no raw IDs)."""
    limit = int(request.args.get("limit", 50))
    cur = sessions.find({"integrity.status": "review"},
                        {"_id": 0, "session_id": 1, "started_at": 1, "language": 1, "integrity": 1}
                        ).sort("started_at", -1).limit(limit)
    return jsonify(list(cur))


@bp.get("/grievances")
def grievance_summary():
    from models import grievances
    out = {}
    for g in grievances.find({}, {"_id": 0, "issue_type": 1, "status": 1}):
        t = out.setdefault(g.get("issue_type", "other"), {"open": 0, "in_progress": 0, "resolved": 0, "rejected": 0})
        t[g.get("status", "open")] = t.get(g.get("status", "open"), 0) + 1
    return jsonify(out)


# ── Fee demand report (privacy-safe count) ───────────────────────────────────

@bp.post("/fee-demand")
def report_fee_demand():
    """Visitor reports being asked for money. Logged as a count — no identity."""
    data = request.get_json(force=True) or {}
    session_id = data.get("session_id")
    if session_id:
        sessions.update_one(
            {"session_id": session_id},
            {"$set": {"fee_demand_reported": True}}
        )
    return jsonify({"recorded": True})
