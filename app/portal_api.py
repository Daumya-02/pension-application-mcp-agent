from functools import wraps
from flask import Blueprint, request, jsonify, g
from oauth import verify_token, ISSUER
import app as portal
import os
from werkzeug.utils import secure_filename
import glob
import json
import re
from flask import abort, render_template

ACCEPTED_AUDIENCES = [ISSUER] + [a.strip() for a in
                                 os.environ.get("MCP_AUDIENCES", "").split(",") if a.strip()]

api = Blueprint("api", __name__, url_prefix="/api")


def _unauthorized(msg):
    resp = jsonify(error="invalid_token", error_description=msg)
    resp.status_code = 401
    resp.headers["WWW-Authenticate"] = 'Bearer error="invalid_token"'
    return resp


def require_scope(scope):
    def deco(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            auth = request.headers.get("Authorization", "")
            if not auth.startswith("Bearer "):
                return _unauthorized("missing bearer token")
            claims = None
            for aud in ACCEPTED_AUDIENCES:
                claims = verify_token(auth[7:], audience=aud)
                if claims:
                    break
            if not claims:
                return _unauthorized("invalid or expired token")
            if claims.get("scope") != scope:
                return jsonify(error="insufficient_scope"), 403
            g.subject = claims["sub"]
            g.role = claims.get("role")
            return fn(*args, **kwargs)
        return wrapper
    return deco


@api.get("/citizen/whoami")
@require_scope("citizen")
def citizen_whoami():
    return jsonify(subject=g.subject, role=g.role)


@api.get("/officer/whoami")
@require_scope("officer")
def officer_whoami():
    return jsonify(subject=g.subject, role=g.role)

@api.get("/citizen/eligibility")
@require_scope("citizen")
def citizen_eligibility():
    mobile = g.subject.split(":", 1)[1]
    hours = portal.deadline_remaining()
    conn = portal.get_db()
    try:
        cur = conn.cursor()
        active = portal.active_application(cur, mobile)
        cur.close()
    finally:
        conn.close()
    window_open = hours is not None
    return jsonify(
        window_open=window_open,
        hours_remaining=hours,
        active_application=(
            {"id": active[0], "application_no": active[1], "status": active[2]}
            if active else None
        ),
        can_apply=window_open and active is None,
        rules=[
            "Applicant must be 60 years or older",
            "Residents of Purvanchal",
            "One active application per applicant",
            "Age proof document required: JPG, PNG or PDF, up to 5 MB",
        ],
    )
    
ALLOWED_EXT = {"pdf", "jpg", "jpeg", "png"}
MAX_BYTES = 5 * 1024 * 1024


@api.post("/citizen/age-proof")
@require_scope("citizen")
def citizen_upload_age_proof():
    mobile = g.subject.split(":", 1)[1]
    f = request.files.get("document")
    if f is None or f.filename == "":
        return jsonify(error="no_file",
                       error_description="attach the file in the 'document' field"), 400
    name = secure_filename(f.filename).lower()
    ext = name.rsplit(".", 1)[-1] if "." in name else ""
    if ext not in ALLOWED_EXT:
        return jsonify(error="bad_type",
                       error_description="JPG, PNG or PDF only"), 400
    content = f.read()
    if not content.startswith(portal.MAGIC[ext]):
        return jsonify(error="bad_content",
                       error_description="file is not a valid JPG, PNG or PDF"), 400
    if len(content) > MAX_BYTES:
        return jsonify(error="too_large",
                       error_description="file is larger than 5 MB"), 413
    os.makedirs(portal.UPLOAD_DIR, exist_ok=True)
    stored = "%s_%s" % (mobile, name)
    with open(os.path.join(portal.UPLOAD_DIR, stored), "wb") as out:
        out.write(content)
    return jsonify(doc_ref=stored), 201

@api.post("/citizen/applications")
@require_scope("citizen")
def citizen_submit():
    mobile = g.subject.split(":", 1)[1]
    body = request.get_json(silent=True) or {}

    # The file must be one this citizen uploaded: name starts with their mobile.
    doc_ref = str(body.get("doc_ref") or "")
    if (os.path.basename(doc_ref) != doc_ref
            or not doc_ref.startswith(mobile + "_")
            or not os.path.isfile(os.path.join(portal.UPLOAD_DIR, doc_ref))):
        return jsonify(error="invalid_doc_ref",
                       error_description="upload the age proof first"), 400

    fields = ("applicant_name", "dob", "gender", "marital_status", "husband_name",
              "village", "block", "bank_account", "ifsc")
    data = {k: str(body.get(k) or "") for k in fields}
    ok, result = portal.submit_application(
        mobile, data, os.path.join(portal.UPLOAD_DIR, doc_ref))

    if not ok:
        if "errors" in result:
            return jsonify(error="validation_failed", errors=result["errors"]), 422
        return jsonify(error="already_applied", existing=result["existing"]), 409

    portal.send_sms(mobile, "Sewa Setu: application %s received. Track at the status "
                            "portal with mobile no. and password (DOB as DDMMYYYY)."
                    % result["application_no"])
    return jsonify(application_no=result["application_no"], id=result["id"]), 201

# officer endpoints
@api.get("/officer/applications")
@require_scope("officer")
def officer_list():
    status = request.args.get("status", "PENDING")
    if status not in ("PENDING", "APPROVED", "REJECTED", "DEEMED_APPROVED", "WITHDRAWN"):
        return jsonify(error="bad_status"), 400
    conn = portal.get_db()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, application_no, applicant_name, block, submitted_at, status "
                    "FROM applications WHERE status = %s ORDER BY submitted_at LIMIT 100",
                    (status,))
        rows = cur.fetchall()
        cur.close()
    finally:
        conn.close()
    return jsonify(applications=[
        {"id": r[0], "application_no": r[1], "applicant_name": r[2], "block": r[3],
         "submitted_at": r[4].isoformat() if r[4] else None, "status": r[5]}
        for r in rows])


@api.get("/officer/applications/<int:app_id>")
@require_scope("officer")
def officer_view(app_id):
    keys = ("application_no", "applicant_name", "mobile", "dob", "gender",
            "marital_status", "husband_name", "village", "block", "bank_account",
            "ifsc", "status", "submitted_at", "decided_at", "decided_by")
    conn = portal.get_db()
    try:
        cur = conn.cursor()
        cur.execute("SELECT %s FROM applications WHERE id = %%s" % ", ".join(keys),
                    (app_id,))
        row = cur.fetchone()
        cur.close()
    finally:
        conn.close()
    if not row:
        return jsonify(error="not_found"), 404
    return jsonify({k: (v.isoformat() if hasattr(v, "isoformat") else v)
                    for k, v in zip(keys, row)})


@api.post("/officer/applications/<int:app_id>/decision")
@require_scope("officer")
def officer_decide(app_id):
    body = request.get_json(silent=True) or {}
    decision = body.get("decision")
    if decision not in ("approve", "reject"):
        return jsonify(error="bad_decision",
                       error_description="decision must be approve or reject"), 400
    new_status = "APPROVED" if decision == "approve" else "REJECTED"
    actor = g.subject.split(":", 1)[1]
    note = str(body.get("note") or "")[:500]
    ok, app_no = portal.decide_application(app_id, new_status, actor, note)
    if not ok:
        return jsonify(error="not_pending",
                       error_description="only a pending application can be decided"), 409
    return jsonify(application_no=app_no, status=new_status), 200

@api.get("/citizen/applications")
@require_scope("citizen")
def citizen_list_applications():
    mobile = g.subject.split(":", 1)[1]
    conn = portal.get_db()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, application_no, block, status, submitted_at, decided_at "
                    "FROM applications WHERE mobile = %s ORDER BY submitted_at DESC",
                    (mobile,))
        rows = cur.fetchall()
        cur.close()
    finally:
        conn.close()
    return jsonify(applications=[
        {"id": r[0], "application_no": r[1], "block": r[2], "status": r[3],
         "submitted_at": r[4].isoformat() if r[4] else None,
         "decided_at": r[5].isoformat() if r[5] else None}
        for r in rows])


@api.post("/citizen/applications/<int:app_id>/withdraw")
@require_scope("citizen")
def citizen_withdraw(app_id):
    mobile = g.subject.split(":", 1)[1]
    ok, app_no = portal.withdraw_pending(app_id, mobile)
    if not ok:
        return jsonify(error="not_pending",
                       error_description="only a pending application can be withdrawn"), 409
    return jsonify(application_no=app_no, status="WITHDRAWN"), 200

EVAL_DIR = os.environ.get("EVAL_RESULTS", "/var/sewasetu/evals")
_ID = re.compile(r"[a-z0-9-]+")


def _eval_results():
    out = []
    for path in sorted(glob.glob(os.path.join(EVAL_DIR, "*.json"))):
        with open(path, encoding="utf-8") as f:
            out.append(json.load(f))
    return out


@portal.app.route("/eval-dashboard")
def eval_dashboard():
    results = _eval_results()
    graded = [r for r in results if r["verdict"] != "ERROR"]
    passed = sum(1 for r in graded if r["verdict"] == "PASS")
    return render_template("eval_dashboard.html", record=None, results=results,
                           models=sorted({r["model"] for r in results}),
                           passed=passed, graded=len(graded),
                           errors=len(results) - len(graded),
                           rate=(100.0 * passed / len(graded)) if graded else 0)


@portal.app.route("/eval-dashboard/<persona_id>")
def eval_detail(persona_id):
    if not _ID.fullmatch(persona_id):
        abort(404)
    path = os.path.join(EVAL_DIR, persona_id + ".json")
    if not os.path.exists(path):
        abort(404)
    with open(path, encoding="utf-8") as f:
        record = json.load(f)
    return render_template("eval_dashboard.html", record=record, results=[], models=[],
                           passed=0, graded=0, errors=0, rate=0)