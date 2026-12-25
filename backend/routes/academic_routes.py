import io
import os
import re
import uuid
from datetime import datetime
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename
from flask import Blueprint, request, jsonify, send_file
from flask_jwt_extended import get_jwt, get_jwt_identity, verify_jwt_in_request
from openpyxl import Workbook
from models import (
    db, User, Batch, Subject, Exam, Student, SchoolProfile, ClassTeacher,
    AcademicSession, SchoolClass, SchoolSection, FeeMaster, TransportMaster,
    StudentTransport, FeeTransaction
)
from decorators import role_required

academic_bp = Blueprint("academic", __name__)

FRONTEND_UPLOADS = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "uploads")
)

ALLOWED_LOGO_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
ACADEMIC_YEAR_REGEX = re.compile(r"^\d{4}-(\d{2}|\d{4})$")
SECTION_REGEX = re.compile(r"^[A-Za-z]+$")


def is_valid_academic_year(year_label):
    return bool(ACADEMIC_YEAR_REGEX.match((year_label or "").strip()))


def is_valid_section_name(name):
    return bool(SECTION_REGEX.match((name or "").strip()))


def _resolve_subjects_by_ids(subject_ids):
    if not isinstance(subject_ids, list) or not subject_ids:
        return []
    clean_ids = []
    for sid in subject_ids:
        try:
            clean_ids.append(int(sid))
        except (TypeError, ValueError):
            continue
    if not clean_ids:
        return []
    return Subject.query.filter(Subject.id.in_(set(clean_ids))).all()


def _resolve_batches_by_ids(batch_ids):
    if not isinstance(batch_ids, list) or not batch_ids:
        return []
    clean_ids = []
    for bid in batch_ids:
        try:
            clean_ids.append(int(bid))
        except (TypeError, ValueError):
            continue
    if not clean_ids:
        return []
    return Batch.query.filter(Batch.id.in_(set(clean_ids))).all()


def _build_admission_no(batch, offset=0):
    academic_year = (batch.academic_year or "0000-00").strip()
    class_label = (batch.name or "Class").strip()
    if batch.class_id:
        cls_obj = SchoolClass.query.get(batch.class_id)
        if cls_obj and cls_obj.name:
            class_label = cls_obj.name.strip()
            if batch.section_id:
                sec_obj = SchoolSection.query.get(batch.section_id)
                if sec_obj and sec_obj.name:
                    class_label = f"{class_label}-{sec_obj.name.strip()}"

    prefix = f"{academic_year}/{class_label}/"
    existing_nos = [
        row[0]
        for row in db.session.query(Student.admission_no)
        .filter(Student.admission_no.like(f"{prefix}%"))
        .all()
    ]

    max_sr = 0
    for adm in existing_nos:
        tail = adm.rsplit("/", 1)[-1]
        if tail.isdigit():
            max_sr = max(max_sr, int(tail))

    next_sr = max_sr + 1 + max(int(offset), 0)
    return f"{prefix}{next_sr:03d}"


def _increment_academic_year(year_label):
    raw = (year_label or "").strip()
    m = re.match(r"^(\d{4})-(\d{2}|\d{4})$", raw)
    if not m:
        return None
    start = int(m.group(1)) + 1
    end_raw = m.group(2)
    if len(end_raw) == 2:
        end = (int(end_raw) + 1) % 100
        return f"{start:04d}-{end:02d}"
    return f"{start:04d}-{int(end_raw) + 1:04d}"


def _increment_class_name(class_name):
    raw = (class_name or "").strip()
    m_prefix = re.match(r"^(.*?)(\d+)(\s*)$", raw)
    if m_prefix:
        prefix, num, suffix = m_prefix.groups()
        return f"{prefix}{int(num) + 1}{suffix}"
    ordinal_map = {
        "nursery": "LKG",
        "lkg": "UKG",
        "ukg": "Class 1",
        "kg": "Class 1",
    }
    return ordinal_map.get(raw.lower())


def compute_fee_total(fm):
    """Calculates full-year class fee (Admission + Monthly*12 + Exam + Other) without transport."""
    if not fm or not fm.is_active:
        return 0.0
    annual_tuition = float(fm.monthly_fee or 0) * 12.0
    return float(
        float(fm.admission_fee or 0) +
        annual_tuition +
        float(fm.exam_fee or 0) +
        float(fm.other_fee or 0)
    )


def refresh_existing_batch_fees():
    """Updates base_fee on existing explicitly-created batches when FeeMaster changes."""
    fee_map = {
        (fm.academic_year, fm.class_id): compute_fee_total(fm)
        for fm in FeeMaster.query.all()
    }
    for b in Batch.query.all():
        if b.class_id is not None:
            b.base_fee = fee_map.get((b.academic_year, b.class_id), 0.0)
    db.session.commit()


# ==========================================
# ACADEMIC SESSIONS, MASTER CLASSES & SECTIONS
# ==========================================

@academic_bp.route("/sessions", methods=["GET", "POST"])
@role_required("admin", "staff", "user")
def handle_sessions():
    if request.method == "POST":
        if get_jwt().get("role") != "admin":
            return jsonify({"error": "Only Admin can create academic sessions"}), 403
        data = request.get_json() or {}
        year_label = (data.get("year_label") or "").strip()
        if not year_label:
            return jsonify({"error": "Academic session label is required"}), 400
        if not is_valid_academic_year(year_label):
            return jsonify({"error": "Invalid Academic Year format. Use numeric format like 2024-25 or 2024-2025"}), 400
        if AcademicSession.query.filter(db.func.lower(AcademicSession.year_label) == year_label.lower()).first():
            return jsonify({"error": "This academic session already exists"}), 400

        sess = AcademicSession(year_label=year_label, is_active=bool(data.get("is_active", True)))
        db.session.add(sess)
        db.session.commit()
        return jsonify({"message": f"Academic session '{year_label}' created", "id": sess.id}), 201

    active_only = request.args.get("active_only", "").lower() in ("1", "true", "yes")
    query = AcademicSession.query
    if active_only:
        query = query.filter(AcademicSession.is_active.is_(True))
    sessions = query.order_by(AcademicSession.year_label.asc()).all()
    return jsonify([{
        "id": s.id,
        "year_label": s.year_label,
        "is_active": True if s.is_active is None else bool(s.is_active)
    } for s in sessions]), 200


@academic_bp.route("/sessions/<int:session_id>/toggle-status", methods=["PATCH"])
@role_required("admin")
def toggle_session_status(session_id):
    sess = AcademicSession.query.get_or_404(session_id)
    current = True if sess.is_active is None else bool(sess.is_active)
    sess.is_active = not current
    db.session.commit()
    status_label = "activated" if sess.is_active else "deactivated"
    return jsonify({
        "message": f"Academic session {sess.year_label} {status_label}",
        "is_active": sess.is_active
    }), 200


@academic_bp.route("/sessions/<int:session_id>", methods=["DELETE"])
@role_required("admin")
def delete_session(session_id):
    sess = AcademicSession.query.get_or_404(session_id)
    db.session.delete(sess)
    db.session.commit()
    return jsonify({"message": "Academic session removed"}), 200


@academic_bp.route("/classes", methods=["GET", "POST"])
@role_required("admin", "staff", "user")
def handle_classes():
    if request.method == "POST":
        if get_jwt().get("role") != "admin":
            return jsonify({"error": "Only Admin can create classes"}), 403
        data = request.get_json() or {}
        name = (data.get("name") or "").strip()
        academic_year = (data.get("academic_year") or "").strip()
        section_id = data.get("section_id")

        if not name:
            return jsonify({"error": "Class name is required"}), 400
        if not academic_year:
            return jsonify({"error": "Please select an Academic Session"}), 400
        if not is_valid_academic_year(academic_year):
            return jsonify({"error": "Invalid Academic Year format. Use numeric format like 2024-25 or 2024-2025"}), 400

        sess = AcademicSession.query.filter_by(year_label=academic_year).first()
        if sess and sess.is_active is False:
            return jsonify({"error": f"Academic session '{academic_year}' is inactive"}), 400

        cls = SchoolClass.query.filter(db.func.lower(SchoolClass.name) == name.lower()).first()
        if not cls:
            cls = SchoolClass(name=name, base_fee=0.00, fee_frequency="monthly")
            db.session.add(cls)
            db.session.flush()

        sec_obj = SchoolSection.query.get(int(section_id)) if section_id else None
        if sec_obj and getattr(sec_obj, "is_active", True) is False:
            return jsonify({"error": f"Section '{sec_obj.name}' is inactive"}), 400

        sec_id_val = sec_obj.id if sec_obj else None
        batch_label = f"{cls.name} - {sec_obj.name}" if sec_obj else cls.name

        existing_batch = Batch.query.filter_by(
            academic_year=academic_year,
            class_id=cls.id,
            section_id=sec_id_val
        ).first()
        if existing_batch:
            return jsonify({"error": f"'{batch_label}' already exists for session {academic_year}"}), 400

        fm = FeeMaster.query.filter_by(academic_year=academic_year, class_id=cls.id).first()
        applicable_fee = compute_fee_total(fm)

        new_batch = Batch(
            name=batch_label,
            academic_year=academic_year,
            class_id=cls.id,
            section_id=sec_id_val,
            base_fee=applicable_fee,
            fee_frequency="monthly",
            is_active=True
        )
        if hasattr(new_batch, "subjects"):
            new_batch.subjects = _resolve_subjects_by_ids(data.get("subject_ids"))

        db.session.add(new_batch)
        db.session.commit()
        return jsonify({
            "message": f"Created '{batch_label}' for session {academic_year}",
            "id": cls.id,
            "batch_id": new_batch.id
        }), 201

    classes = SchoolClass.query.order_by(SchoolClass.name.asc()).all()
    return jsonify([{
        "id": c.id,
        "name": c.name
    } for c in classes]), 200


@academic_bp.route("/classes/<int:class_id>", methods=["DELETE"])
@role_required("admin")
def delete_class(class_id):
    cls = SchoolClass.query.get_or_404(class_id)
    db.session.delete(cls)
    db.session.commit()
    return jsonify({"message": "Master class removed"}), 200


@academic_bp.route("/sections", methods=["GET", "POST"])
@role_required("admin", "staff", "user")
def handle_sections():
    if request.method == "POST":
        if get_jwt().get("role") != "admin":
            return jsonify({"error": "Only Admin can create sections"}), 403
        data = request.get_json() or {}
        name = (data.get("name") or "").strip().upper()
        if not name:
            return jsonify({"error": "Section name is required"}), 400
        if not is_valid_section_name(name):
            return jsonify({"error": "Section name must contain letters only (e.g., A, B, C)"}), 400
        if SchoolSection.query.filter(db.func.lower(SchoolSection.name) == name.lower()).first():
            return jsonify({"error": "This section already exists"}), 400

        sec_kwargs = {"name": name}
        if hasattr(SchoolSection, "is_active"):
            sec_kwargs["is_active"] = bool(data.get("is_active", True))
        sec = SchoolSection(**sec_kwargs)
        db.session.add(sec)
        db.session.commit()
        return jsonify({"message": f"Section '{name}' added", "id": sec.id}), 201

    active_only = request.args.get("active_only", "").lower() in ("1", "true", "yes")
    query = SchoolSection.query
    if active_only and hasattr(SchoolSection, "is_active"):
        query = query.filter(SchoolSection.is_active.is_(True))
    sections = query.order_by(SchoolSection.name.asc()).all()
    return jsonify([{
        "id": s.id,
        "name": s.name,
        "is_active": True if getattr(s, "is_active", None) is None else bool(s.is_active)
    } for s in sections]), 200


@academic_bp.route("/sections/<int:section_id>/toggle-status", methods=["PATCH"])
@role_required("admin")
def toggle_section_status(section_id):
    sec = SchoolSection.query.get_or_404(section_id)
    if not hasattr(sec, "is_active"):
        return jsonify({"error": "Section active status is not enabled in schema"}), 400
    current = True if sec.is_active is None else bool(sec.is_active)
    sec.is_active = not current
    db.session.commit()
    return jsonify({
        "message": f"Section '{sec.name}' {'activated' if sec.is_active else 'deactivated'}",
        "is_active": sec.is_active
    }), 200


@academic_bp.route("/sections/<int:section_id>", methods=["DELETE"])
@role_required("admin")
def delete_section(section_id):
    sec = SchoolSection.query.get_or_404(section_id)
    db.session.delete(sec)
    db.session.commit()
    return jsonify({"message": "Section removed"}), 200


# ==========================================
# FEE MASTER
# ==========================================

@academic_bp.route("/fee-master", methods=["GET", "POST"])
@role_required("admin", "staff", "user")
def handle_fee_master():
    if request.method == "POST":
        if get_jwt().get("role") != "admin":
            return jsonify({"error": "Only Admin can configure Fee Master"}), 403
        data = request.get_json() or {}
        academic_year = (data.get("academic_year") or "").strip()
        class_id = data.get("class_id")

        if not academic_year or not class_id:
            return jsonify({"error": "Academic Session and Class are required"}), 400
        if not is_valid_academic_year(academic_year):
            return jsonify({"error": "Invalid Academic Year format. Use numeric format like 2024-25 or 2024-2025"}), 400

        existing = FeeMaster.query.filter_by(
            academic_year=academic_year,
            class_id=int(class_id)
        ).first()
        if existing:
            return jsonify({"error": "Fee structure already exists for this Session & Class. Click Edit to update it."}), 400

        fm = FeeMaster(
            academic_year=academic_year,
            class_id=int(class_id),
            admission_fee=float(data.get("admission_fee") or 0),
            monthly_fee=float(data.get("monthly_fee") or 0),
            exam_fee=float(data.get("exam_fee") or 0),
            other_fee=float(data.get("other_fee") or 0),
            is_active=bool(data.get("is_active", True))
        )
        db.session.add(fm)
        db.session.commit()
        refresh_existing_batch_fees()
        return jsonify({"message": "Fee structure created and applied to all sections of this class", "id": fm.id}), 201

    class_map = {c.id: c.name for c in SchoolClass.query.all()}
    records = FeeMaster.query.order_by(FeeMaster.academic_year.desc(), FeeMaster.class_id.asc()).all()
    return jsonify([{
        "id": r.id,
        "academic_year": r.academic_year,
        "class_id": r.class_id,
        "class_name": class_map.get(r.class_id, "N/A"),
        "admission_fee": float(r.admission_fee or 0),
        "monthly_fee": float(r.monthly_fee or 0),
        "annual_monthly_fee": float(r.monthly_fee or 0) * 12.0,
        "exam_fee": float(r.exam_fee or 0),
        "other_fee": float(r.other_fee or 0),
        "total_fee": compute_fee_total(r),
        "is_active": True if r.is_active is None else bool(r.is_active)
    } for r in records]), 200


@academic_bp.route("/fee-master/<int:fm_id>", methods=["PUT"])
@role_required("admin")
def update_fee_master(fm_id):
    fm = FeeMaster.query.get_or_404(fm_id)
    data = request.get_json() or {}

    if "academic_year" in data and data["academic_year"]:
        academic_year = data["academic_year"].strip()
        if not is_valid_academic_year(academic_year):
            return jsonify({"error": "Invalid Academic Year format. Use numeric format like 2024-25 or 2024-2025"}), 400
        fm.academic_year = academic_year
    if "class_id" in data and data["class_id"]:
        fm.class_id = int(data["class_id"])

    fm.admission_fee = float(data.get("admission_fee", fm.admission_fee or 0))
    fm.monthly_fee = float(data.get("monthly_fee", fm.monthly_fee or 0))
    fm.exam_fee = float(data.get("exam_fee", fm.exam_fee or 0))
    fm.other_fee = float(data.get("other_fee", fm.other_fee or 0))
    if "is_active" in data:
        fm.is_active = bool(data["is_active"])

    db.session.commit()
    refresh_existing_batch_fees()
    return jsonify({"message": "Fee Master updated across all sections"}), 200


@academic_bp.route("/fee-master/<int:fm_id>/toggle-status", methods=["PATCH"])
@role_required("admin")
def toggle_fee_master_status(fm_id):
    fm = FeeMaster.query.get_or_404(fm_id)
    current = True if fm.is_active is None else bool(fm.is_active)
    fm.is_active = not current
    db.session.commit()
    refresh_existing_batch_fees()
    status_label = "activated" if fm.is_active else "deactivated"
    return jsonify({
        "message": f"Fee structure {status_label}",
        "is_active": fm.is_active
    }), 200


# ==========================================
# TRANSPORT MASTER & STUDENT TRANSPORT ASSIGNMENTS
# ==========================================

@academic_bp.route("/transport-master", methods=["GET", "POST"])
@role_required("admin", "staff", "user")
def handle_transport_master():
    if request.method == "POST":
        if get_jwt().get("role") != "admin":
            return jsonify({"error": "Only Admin can configure Transport Master"}), 403
        data = request.get_json() or {}
        academic_year = (data.get("academic_year") or "").strip()
        destination = (data.get("destination") or "").strip()
        monthly_fee = float(data.get("monthly_fee") or 0)

        if not academic_year or not destination:
            return jsonify({"error": "Academic Session and Destination are required"}), 400
        if not is_valid_academic_year(academic_year):
            return jsonify({"error": "Invalid Academic Year format. Use numeric format like 2024-25 or 2024-2025"}), 400

        existing = TransportMaster.query.filter(
            TransportMaster.academic_year == academic_year,
            db.func.lower(TransportMaster.destination) == destination.lower()
        ).first()
        if existing:
            return jsonify({"error": f"Destination '{destination}' already exists for session {academic_year}. Click Edit to modify it."}), 400

        tm = TransportMaster(
            academic_year=academic_year,
            destination=destination,
            monthly_fee=monthly_fee,
            is_active=bool(data.get("is_active", True))
        )
        db.session.add(tm)
        db.session.commit()
        return jsonify({"message": f"Transport destination '{destination}' added for {academic_year}", "id": tm.id}), 201

    records = TransportMaster.query.order_by(TransportMaster.academic_year.desc(), TransportMaster.destination.asc()).all()
    return jsonify([{
        "id": r.id,
        "academic_year": r.academic_year,
        "destination": r.destination,
        "monthly_fee": float(r.monthly_fee or 0),
        "is_active": True if r.is_active is None else bool(r.is_active)
    } for r in records]), 200


@academic_bp.route("/transport-master/<int:tm_id>", methods=["PUT"])
@role_required("admin")
def update_transport_master(tm_id):
    tm = TransportMaster.query.get_or_404(tm_id)
    data = request.get_json() or {}

    if "academic_year" in data and data["academic_year"]:
        academic_year = data["academic_year"].strip()
        if not is_valid_academic_year(academic_year):
            return jsonify({"error": "Invalid Academic Year format. Use numeric format like 2024-25 or 2024-2025"}), 400
        tm.academic_year = academic_year
    if "destination" in data and data["destination"]:
        new_dest = data["destination"].strip()
        conflict = TransportMaster.query.filter(
            TransportMaster.academic_year == tm.academic_year,
            db.func.lower(TransportMaster.destination) == new_dest.lower(),
            TransportMaster.id != tm.id
        ).first()
        if conflict:
            return jsonify({"error": f"Destination '{new_dest}' already exists in {tm.academic_year}"}), 400
        tm.destination = new_dest

    if "monthly_fee" in data:
        tm.monthly_fee = float(data["monthly_fee"] or 0)
    if "is_active" in data:
        tm.is_active = bool(data["is_active"])

    db.session.commit()
    return jsonify({"message": f"Transport destination '{tm.destination}' updated"}), 200


@academic_bp.route("/transport-master/<int:tm_id>/toggle-status", methods=["PATCH"])
@role_required("admin")
def toggle_transport_master_status(tm_id):
    tm = TransportMaster.query.get_or_404(tm_id)
    current = True if tm.is_active is None else bool(tm.is_active)
    tm.is_active = not current
    db.session.commit()
    status_label = "activated" if tm.is_active else "deactivated"
    return jsonify({
        "message": f"Transport destination '{tm.destination}' {status_label}",
        "is_active": tm.is_active
    }), 200


@academic_bp.route("/student-transport", methods=["GET", "POST"])
@role_required("admin", "user")
def handle_student_transport():
    if request.method == "POST":
        data = request.get_json() or {}
        student_id = int(data.get("student_id") or 0)
        transport_id = int(data.get("transport_id") or 0)
        months = [m.strip() for m in data.get("selected_months", []) if m.strip()]

        if not student_id or not transport_id:
            return jsonify({"error": "Student and Transport Destination are required"}), 400
        if not months:
            return jsonify({"error": "Please select at least one month"}), 400

        student = Student.query.get_or_404(student_id)
        tm = TransportMaster.query.get_or_404(transport_id)
        if tm.is_active is False:
            return jsonify({"error": "Selected transport destination is currently inactive"}), 400

        monthly_rate = float(tm.monthly_fee or 0)
        total_transport_fee = round(monthly_rate * len(months), 2)
        months_str = ", ".join(months)

        record = StudentTransport.query.filter_by(student_id=student.id).first()
        if record:
            record.transport_id = tm.id
            record.selected_months = months_str
            record.monthly_rate = monthly_rate
            record.total_transport_fee = total_transport_fee
        else:
            record = StudentTransport(
                student_id=student.id,
                transport_id=tm.id,
                selected_months=months_str,
                monthly_rate=monthly_rate,
                total_transport_fee=total_transport_fee
            )
            db.session.add(record)

        db.session.commit()
        return jsonify({
            "message": f"Assigned '{tm.destination}' ({len(months)} months = ₹{total_transport_fee:,.2f}) to {student.full_name}",
            "id": record.id,
            "total_transport_fee": total_transport_fee
        }), 201

    assignments = StudentTransport.query.order_by(StudentTransport.id.desc()).all()
    student_map = {s.id: s for s in Student.query.all()}
    batch_map = {b.id: b for b in Batch.query.all()}
    tm_map = {t.id: t for t in TransportMaster.query.all()}

    result = []
    for a in assignments:
        stu = student_map.get(a.student_id)
        if not stu:
            continue
        b = batch_map.get(stu.batch_id)
        tm = tm_map.get(a.transport_id)
        months_list = [m.strip() for m in (a.selected_months or "").split(",") if m.strip()]
        result.append({
            "id": a.id,
            "student_id": stu.id,
            "admission_no": stu.admission_no,
            "student_name": stu.full_name,
            "batch": f"{b.name} ({b.academic_year})" if b else "N/A",
            "academic_year": b.academic_year if b else "",
            "class_id": b.class_id if b else None,
            "section_id": b.section_id if b else None,
            "transport_id": a.transport_id,
            "destination": tm.destination if tm else "N/A",
            "selected_months": months_list,
            "months_count": len(months_list),
            "monthly_rate": float(a.monthly_rate or 0),
            "total_transport_fee": float(a.total_transport_fee or 0)
        })
    return jsonify(result), 200


@academic_bp.route("/student-transport/<int:assign_id>", methods=["DELETE"])
@role_required("admin", "user")
def delete_student_transport(assign_id):
    record = StudentTransport.query.get_or_404(assign_id)
    db.session.delete(record)
    db.session.commit()
    return jsonify({"message": "Student transport assignment removed"}), 200


# ==========================================
# BATCHES
# ==========================================

@academic_bp.route("/batches", methods=["GET", "POST"])
@role_required("admin", "staff", "user")
def handle_batches():
    if request.method == "POST":
        if get_jwt().get("role") != "admin":
            return jsonify({"error": "Only Admin can create batches"}), 403
        data = request.get_json() or {}
        raw_name = (data.get("name") or "").strip()
        academic_year = (data.get("academic_year") or "").strip()
        if not raw_name or not academic_year:
            return jsonify({"error": "Class name and academic session are required"}), 400
        if not is_valid_academic_year(academic_year):
            return jsonify({"error": "Invalid Academic Year format. Use numeric format like 2024-25 or 2024-2025"}), 400

        sess = AcademicSession.query.filter_by(year_label=academic_year).first()
        if sess and sess.is_active is False:
            return jsonify({"error": f"Academic session '{academic_year}' is inactive"}), 400

        cls_obj = SchoolClass.query.filter(db.func.lower(SchoolClass.name) == raw_name.lower()).first()
        sec_obj = SchoolSection.query.get(int(data["section_id"])) if data.get("section_id") else None
        if sec_obj and getattr(sec_obj, "is_active", True) is False:
            return jsonify({"error": f"Section '{sec_obj.name}' is inactive"}), 400

        full_name = f"{cls_obj.name} - {sec_obj.name}" if (cls_obj and sec_obj) else (
            f"{raw_name} - {sec_obj.name}" if sec_obj else raw_name
        )

        fm = FeeMaster.query.filter_by(academic_year=academic_year, class_id=cls_obj.id).first() if cls_obj else None
        default_fee = compute_fee_total(fm) if fm else float(data.get("base_fee") or 0)

        batch = Batch(
            name=full_name,
            academic_year=academic_year,
            class_id=cls_obj.id if cls_obj else data.get("class_id"),
            section_id=sec_obj.id if sec_obj else data.get("section_id"),
            base_fee=data.get("base_fee", default_fee),
            fee_frequency=data.get("fee_frequency", "monthly"),
            is_active=bool(data.get("is_active", True))
        )
        if hasattr(batch, "subjects"):
            batch.subjects = _resolve_subjects_by_ids(data.get("subject_ids"))

        db.session.add(batch)
        db.session.commit()
        return jsonify({"message": "Batch created", "id": batch.id}), 201

    batches = Batch.query.order_by(Batch.academic_year.asc(), Batch.name.asc()).all()
    return jsonify([{
        "id": b.id,
        "name": b.name,
        "academic_year": b.academic_year,
        "class_id": b.class_id,
        "section_id": b.section_id,
        "base_fee": float(b.base_fee or 0),
        "fee_frequency": b.fee_frequency,
        "is_active": True if getattr(b, "is_active", None) is None else bool(b.is_active),
        "student_count": Student.query.filter_by(batch_id=b.id).count(),
        "subject_ids": [s.id for s in getattr(b, "subjects", []) or []],
        "subjects": [{"id": s.id, "subject_name": s.subject_name} for s in (getattr(b, "subjects", []) or [])]
    } for b in batches]), 200


@academic_bp.route("/batches/<int:batch_id>/subjects", methods=["PUT"])
@role_required("admin")
def update_batch_subjects(batch_id):
    batch = Batch.query.get_or_404(batch_id)
    if not hasattr(batch, "subjects"):
        return jsonify({"error": "Batch subjects mapping is not enabled in models.py"}), 400
    data = request.get_json() or {}
    batch.subjects = _resolve_subjects_by_ids(data.get("subject_ids"))
    db.session.commit()
    return jsonify({
        "message": f"Updated subjects for '{batch.name}'",
        "subject_ids": [s.id for s in batch.subjects]
    }), 200


@academic_bp.route("/batches/<int:batch_id>/toggle-status", methods=["PATCH"])
@role_required("admin")
def toggle_batch_status(batch_id):
    batch = Batch.query.get_or_404(batch_id)
    current = True if getattr(batch, "is_active", None) is None else bool(batch.is_active)
    batch.is_active = not current
    db.session.commit()
    status_label = "activated" if batch.is_active else "deactivated"
    return jsonify({
        "message": f"Class '{batch.name}' ({batch.academic_year}) {status_label}",
        "is_active": batch.is_active
    }), 200


@academic_bp.route("/batches/<int:batch_id>", methods=["DELETE"])
@role_required("admin")
def delete_batch(batch_id):
    batch = Batch.query.get_or_404(batch_id)
    if Student.query.filter_by(batch_id=batch.id).first():
        return jsonify({"error": "Cannot delete a class batch that already has admitted students."}), 400
    db.session.delete(batch)
    db.session.commit()
    return jsonify({"message": "Class batch removed"}), 200


# ==========================================
# SUBJECTS & EXAMS
# ==========================================

@academic_bp.route("/subjects", methods=["GET", "POST"])
@role_required("admin", "staff")
def handle_subjects():
    if request.method == "POST":
        if get_jwt().get("role") != "admin":
            return jsonify({"error": "Only Admin can add subjects"}), 403

        data = request.get_json() or {}
        subject_name = (data.get("subject_name") or "").strip()

        if not subject_name:
            return jsonify({"error": "Subject name is required"}), 400

        subject = Subject(
            subject_name=subject_name,
            is_optional=bool(data.get("is_optional", False))
        )
        db.session.add(subject)
        db.session.commit()
        return jsonify({"message": "Subject added successfully", "id": subject.id}), 201

    subjects = Subject.query.order_by(Subject.id.desc()).all()
    return jsonify([{
        "id": s.id,
        "subject_name": s.subject_name,
        "is_optional": s.is_optional
    } for s in subjects]), 200


@academic_bp.route("/subjects/<int:subject_id>", methods=["DELETE"])
@role_required("admin")
def delete_subject(subject_id):
    subject = Subject.query.get_or_404(subject_id)
    db.session.delete(subject)
    db.session.commit()
    return jsonify({"message": "Subject removed"}), 200


@academic_bp.route("/exams", methods=["GET", "POST"])
@role_required("admin", "staff", "user")
def handle_exams():
    role = get_jwt().get("role")

    if request.method == "POST":
        if role != "admin":
            return jsonify({"error": "Only Admin can create exams"}), 403

        data = request.get_json() or {}
        name = (data.get("name") or "").strip()
        academic_year = (data.get("academic_year") or "").strip() or None
        max_marks = float(data.get("max_marks") or 0)
        is_active = bool(data.get("is_active", True))

        if not name:
            return jsonify({"error": "Exam name is required"}), 400
        if academic_year and not is_valid_academic_year(academic_year):
            return jsonify({"error": "Invalid Academic Year format. Use numeric format like 2024-25 or 2024-2025"}), 400
        if max_marks <= 0:
            return jsonify({"error": "Maximum marks must be greater than 0"}), 400

        exam = Exam(
            name=name,
            academic_year=academic_year,
            max_marks=max_marks,
            is_active=is_active
        )
        db.session.add(exam)
        db.session.commit()
        return jsonify({
            "message": f"Exam '{exam.name}' created",
            "id": exam.id,
            "max_marks": exam.max_marks,
            "is_active": exam.is_active
        }), 201

    query = Exam.query
    if role == "staff":
        query = query.filter(Exam.is_active.is_(True))

    exams = query.order_by(Exam.id.desc()).all()
    return jsonify([{
        "id": ex.id,
        "name": ex.name,
        "academic_year": ex.academic_year or "",
        "max_marks": float(ex.max_marks or 0),
        "is_active": bool(ex.is_active)
    } for ex in exams]), 200


@academic_bp.route("/exams/<int:exam_id>", methods=["PUT"])
@role_required("admin")
def update_exam(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    data = request.get_json() or {}

    if "name" in data:
        name = (data.get("name") or "").strip()
        if not name:
            return jsonify({"error": "Exam name cannot be empty"}), 400
        exam.name = name

    if "academic_year" in data:
        academic_year = (data.get("academic_year") or "").strip() or None
        if academic_year and not is_valid_academic_year(academic_year):
            return jsonify({"error": "Invalid Academic Year format. Use numeric format like 2024-25 or 2024-2025"}), 400
        exam.academic_year = academic_year

    if "max_marks" in data:
        max_marks = float(data.get("max_marks") or 0)
        if max_marks <= 0:
            return jsonify({"error": "Maximum marks must be greater than 0"}), 400
        exam.max_marks = max_marks

    if "is_active" in data:
        exam.is_active = bool(data["is_active"])

    db.session.commit()
    return jsonify({"message": f"Exam '{exam.name}' updated successfully"}), 200


@academic_bp.route("/exams/<int:exam_id>/toggle-status", methods=["PATCH"])
@role_required("admin")
def toggle_exam_status(exam_id):
    exam = Exam.query.get_or_404(exam_id)
    exam.is_active = not bool(exam.is_active)
    db.session.commit()
    state = "activated (visible to teachers)" if exam.is_active else "deactivated (hidden from teachers)"
    return jsonify({
        "message": f"Exam '{exam.name}' {state}",
        "is_active": exam.is_active
    }), 200


# ==========================================
# STAFF & USERS
# ==========================================

@academic_bp.route("/staff", methods=["GET", "POST"])
@role_required("admin")
def handle_staff():
    if request.method == "POST":
        try:
            data = request.get_json() or {}
            email = (data.get("email") or "").strip().lower()
            name = (data.get("name") or "").strip()
            phone = (data.get("phone") or "").strip()
            password = data.get("password") or ""
            role = (data.get("role") or "staff").strip().lower()
            is_active = bool(data.get("is_active", True))

            if not name or not email or not password:
                return jsonify({"error": "Name, email, and password are required"}), 400

            if User.query.filter(db.func.lower(User.email) == email).first():
                return jsonify({"error": "Email already registered"}), 400

            if role not in ["staff", "user"]:
                return jsonify({"error": "Invalid role selected"}), 400

            account = User(
                name=name,
                email=email,
                phone=phone or "0000000000",
                role=role,
                is_active=is_active
            )
            account.set_password(password)
            db.session.add(account)
            db.session.flush()

            if role == "staff":
                if data.get("is_class_teacher"):
                    for b_id in set(data.get("class_teacher_batch_ids", [])):
                        db.session.add(ClassTeacher(staff_id=account.id, batch_id=int(b_id)))

                if hasattr(account, "teaching_batches"):
                    account.teaching_batches = _resolve_batches_by_ids(data.get("teaching_batch_ids"))

                for s_id in set(data.get("subject_ids", [])):
                    subj = Subject.query.get(int(s_id))
                    if subj:
                        subj.staff_id = account.id

            db.session.commit()
            return jsonify({"message": f"{role.capitalize()} account created", "id": account.id}), 201
        except Exception as e:
            db.session.rollback()
            return jsonify({"error": str(e)}), 500

    accounts = User.query.filter(User.role.in_(["staff", "user"])).order_by(User.id.desc()).all()
    batch_map = {b.id: f"{b.name} ({b.academic_year})" for b in Batch.query.all()}
    all_subjects = Subject.query.all()
    all_ct = ClassTeacher.query.all()

    result = []
    for u in accounts:
        ct_batch_ids = [ct.batch_id for ct in all_ct if ct.staff_id == u.id and ct.batch_id in batch_map]
        ct_batches = [{"id": bid, "name": batch_map[bid]} for bid in ct_batch_ids]
        assigned_subj_objs = [s for s in all_subjects if s.staff_id == u.id]
        teach_batch_objs = list(getattr(u, "teaching_batches", []) or [])

        result.append({
            "id": u.id,
            "name": u.name,
            "role": u.role,
            "email": u.email,
            "phone": u.phone,
            "is_active": True if u.is_active is None else bool(u.is_active),
            "is_class_teacher": len(ct_batches) > 0,
            "class_teacher_batch_ids": ct_batch_ids,
            "class_teacher_batches": ct_batches,
            "teaching_batch_ids": [b.id for b in teach_batch_objs],
            "teaching_batches": [{"id": b.id, "name": f"{b.name} ({b.academic_year})"} for b in teach_batch_objs],
            "subject_ids": [s.id for s in assigned_subj_objs],
            "subjects": [{"id": s.id, "subject_name": s.subject_name} for s in assigned_subj_objs],
            "assigned_subjects": [s.subject_name for s in assigned_subj_objs]
        })

    return jsonify(result), 200


@academic_bp.route("/staff/<int:user_id>", methods=["PUT"])
@role_required("admin")
def update_staff_or_user(user_id):
    try:
        account = User.query.get_or_404(user_id)
        if account.role not in ["staff", "user"]:
            return jsonify({"error": "Cannot modify admin accounts here"}), 403

        data = request.get_json() or {}
        name = (data.get("name") or "").strip()
        email = (data.get("email") or "").strip().lower()
        phone = (data.get("phone") or "").strip()
        role = (data.get("role") or account.role).strip().lower()
        password = (data.get("password") or "").strip()

        if not name or not email:
            return jsonify({"error": "Name and email are required"}), 400

        existing = User.query.filter(db.func.lower(User.email) == email, User.id != account.id).first()
        if existing:
            return jsonify({"error": "Another account already uses this email"}), 400

        if role not in ["staff", "user"]:
            return jsonify({"error": "Invalid role"}), 400

        account.name = name
        account.email = email
        account.phone = phone or account.phone
        account.role = role
        if "is_active" in data:
            account.is_active = bool(data["is_active"])
        if password:
            account.set_password(password)

        ClassTeacher.query.filter_by(staff_id=account.id).delete()
        if hasattr(account, "teaching_batches"):
            account.teaching_batches = []
        for subj in Subject.query.filter_by(staff_id=account.id).all():
            subj.staff_id = None

        if role == "staff":
            if data.get("is_class_teacher"):
                for b_id in set(data.get("class_teacher_batch_ids", [])):
                    db.session.add(ClassTeacher(staff_id=account.id, batch_id=int(b_id)))

            if hasattr(account, "teaching_batches"):
                account.teaching_batches = _resolve_batches_by_ids(data.get("teaching_batch_ids"))

            for s_id in set(data.get("subject_ids", [])):
                subj = Subject.query.get(int(s_id))
                if subj:
                    subj.staff_id = account.id

        db.session.commit()
        return jsonify({"message": f"{account.name} updated successfully"}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500


@academic_bp.route("/staff/<int:user_id>/toggle-status", methods=["PATCH"])
@role_required("admin")
def toggle_staff_status(user_id):
    account = User.query.get_or_404(user_id)
    if account.role not in ["staff", "user"]:
        return jsonify({"error": "Cannot deactivate admin accounts"}), 403

    current_state = True if account.is_active is None else bool(account.is_active)
    account.is_active = not current_state
    db.session.commit()
    status_text = "activated" if account.is_active else "deactivated"
    return jsonify({
        "message": f"{account.name} has been {status_text}",
        "is_active": account.is_active
    }), 200


@academic_bp.route("/my-assignments", methods=["GET"])
@role_required("staff", "admin")
def get_my_assignments():
    staff_id = int(get_jwt_identity())
    staff_user = User.query.get(staff_id)

    all_batches = {b.id: b for b in Batch.query.all()}
    ct_records = ClassTeacher.query.filter_by(staff_id=staff_id).all()
    ct_batches = [
        {
            "id": all_batches[ct.batch_id].id,
            "name": f"{all_batches[ct.batch_id].name} ({all_batches[ct.batch_id].academic_year})",
            "academic_year": all_batches[ct.batch_id].academic_year
        }
        for ct in ct_records if ct.batch_id in all_batches
    ]

    teaching_batches = [
        {
            "id": b.id,
            "name": f"{b.name} ({b.academic_year})",
            "academic_year": b.academic_year
        }
        for b in (getattr(staff_user, "teaching_batches", []) or [])
    ]

    assigned_subjects = Subject.query.filter_by(staff_id=staff_id).all()
    subjects_list = [
        {
            "id": s.id,
            "subject_name": s.subject_name,
            "is_optional": s.is_optional
        }
        for s in assigned_subjects
    ]

    return jsonify({
        "class_teacher_batches": ct_batches,
        "teaching_batches": teaching_batches,
        "assigned_subjects": subjects_list
    }), 200


# ==========================================
# STUDENTS
# ==========================================

def resolve_batch_from_payload(data):
    """Finds the explicitly created Batch for (academic_year, class_id, section_id) and checks session status."""
    if data.get("academic_year") and data.get("class_id"):
        academic_year = data["academic_year"].strip()
        if not is_valid_academic_year(academic_year):
            return None, "Invalid Academic Year format. Use numeric format like 2024-25 or 2024-2025."
        sess = AcademicSession.query.filter_by(year_label=academic_year).first()
        if sess and sess.is_active is False:
            return None, f"Academic session {academic_year} is inactive. Cannot admit students into an inactive session."

        class_id = int(data["class_id"])
        section_id = int(data["section_id"]) if data.get("section_id") else None

        batch = Batch.query.filter_by(
            academic_year=academic_year,
            class_id=class_id,
            section_id=section_id
        ).first()
        if not batch:
            batch = Batch.query.filter_by(
                academic_year=academic_year,
                class_id=class_id
            ).first()
        if not batch:
            return None, "This Class & Section has not been created for the selected Academic Session yet."
        if getattr(batch, "is_active", True) is False:
            return None, f"'{batch.name}' is currently inactive."
        return batch, None

    if data.get("batch_id"):
        batch = Batch.query.get_or_404(int(data["batch_id"]))
        sess = AcademicSession.query.filter_by(year_label=batch.academic_year).first()
        if sess and sess.is_active is False:
            return None, f"Academic session {batch.academic_year} is inactive."
        return batch, None

    return None, "Academic Session, Class, and Section are required."


def _create_student_record(data):
    batch, err = resolve_batch_from_payload(data)
    if err:
        return None, err

    fm = FeeMaster.query.filter_by(academic_year=batch.academic_year, class_id=batch.class_id).first() if batch.class_id else None
    applicable_fee = compute_fee_total(fm) if fm else float(batch.base_fee or 0)

    discount = float(data.get("discount_amount") or 0)
    net_fee = max(applicable_fee - discount, 0)

    for attempt in range(3):
        admission_no = _build_admission_no(batch, offset=attempt)
        student = Student(
            admission_no=admission_no,
            batch_id=batch.id,
            full_name=(data.get("full_name") or "").strip(),
            udise_no=(data.get("udise_no") or "").strip() or None,
            pen_no=(data.get("pen_no") or "").strip() or None,
            student_aadhaar=(data.get("student_aadhaar") or "").strip() or None,
            father_name=(data.get("father_name") or "").strip(),
            father_occupation=(data.get("father_occupation") or "").strip() or None,
            father_aadhaar=(data.get("father_aadhaar") or "").strip() or None,
            mother_name=(data.get("mother_name") or "").strip(),
            mother_aadhaar=(data.get("mother_aadhaar") or "").strip() or None,
            phone=(data.get("phone") or "").strip(),
            email=(data.get("email") or "").strip().lower(),
            address=(data.get("address") or "").strip() or None,
            discount_amount=discount,
            net_fee=net_fee,
            is_active=True,
            is_promoted=False,
        )
        db.session.add(student)
        try:
            db.session.commit()
            return student, None
        except IntegrityError:
            db.session.rollback()
            if attempt == 2:
                return None, "Could not generate a unique admission number. Please try again."

    return None, "Could not admit student."


@academic_bp.route("/students", methods=["GET", "POST"])
@role_required("admin", "staff", "user")
def list_or_create_students():
    if request.method == "POST":
        if get_jwt().get("role") not in ["admin", "user"]:
            return jsonify({"error": "Access forbidden for your role"}), 403
        data = request.get_json() or {}
        student, err = _create_student_record(data)
        if err:
            return jsonify({"error": err}), 400
        return jsonify({
            "message": "Student admitted successfully",
            "id": student.id,
            "student_id": student.id,
            "admission_no": student.admission_no,
            "net_fee": float(student.net_fee)
        }), 201

    students = Student.query.order_by(Student.id.desc()).all()
    batches = {b.id: b for b in Batch.query.all()}
    sections = {s.id: s.name for s in SchoolSection.query.all()}
    return jsonify([{
        "student_id": s.id,
        "admission_no": s.admission_no,
        "full_name": s.full_name,
        "batch_id": s.batch_id,
        "batch": f"{batches[s.batch_id].name} ({batches[s.batch_id].academic_year})" if s.batch_id in batches else "N/A",
        "academic_year": batches[s.batch_id].academic_year if s.batch_id in batches else "",
        "class_id": batches[s.batch_id].class_id if s.batch_id in batches else None,
        "section_id": batches[s.batch_id].section_id if s.batch_id in batches else None,
        "section_name": sections.get(batches[s.batch_id].section_id, "") if (s.batch_id in batches and batches[s.batch_id].section_id) else "",
        "father_name": s.father_name,
        "mother_name": s.mother_name,
        "phone": s.phone,
        "email": s.email,
        "udise_no": s.udise_no or "",
        "pen_no": s.pen_no or "",
        "is_active": True if getattr(s, "is_active", None) is None else bool(s.is_active),
        "is_promoted": bool(getattr(s, "is_promoted", False)),
    } for s in students]), 200


@academic_bp.route("/students/admit", methods=["POST"])
@role_required("admin", "user")
def admit_student():
    data = request.get_json() or {}
    student, err = _create_student_record(data)
    if err:
        return jsonify({"error": err}), 400

    return jsonify({
        "message": "Student admitted successfully",
        "id": student.id,
        "student_id": student.id,
        "admission_no": student.admission_no,
        "net_fee": float(student.net_fee)
    }), 201


@academic_bp.route("/students/<int:student_id>", methods=["GET", "PUT"])
@role_required("admin", "user")
def manage_single_student(student_id):
    student = Student.query.get_or_404(student_id)
    batch_obj = Batch.query.get(student.batch_id)

    if request.method == "GET":
        return jsonify({
            "id": student.id,
            "admission_no": student.admission_no,
            "batch_id": student.batch_id,
            "academic_year": batch_obj.academic_year if batch_obj else "",
            "class_id": batch_obj.class_id if batch_obj else "",
            "section_id": batch_obj.section_id if batch_obj else "",
            "full_name": student.full_name,
            "udise_no": student.udise_no or "",
            "pen_no": student.pen_no or "",
            "student_aadhaar": student.student_aadhaar or "",
            "father_name": student.father_name,
            "father_occupation": student.father_occupation or "",
            "father_aadhaar": student.father_aadhaar or "",
            "mother_name": student.mother_name,
            "mother_aadhaar": student.mother_aadhaar or "",
            "phone": student.phone,
            "email": student.email,
            "address": student.address or "",
            "discount_amount": float(student.discount_amount or 0),
            "net_fee": float(student.net_fee),
            "is_active": True if getattr(student, "is_active", None) is None else bool(student.is_active),
            "is_promoted": bool(getattr(student, "is_promoted", False)),
        }), 200

    data = request.get_json() or {}
    if data.get("academic_year") and data.get("class_id"):
        batch, err = resolve_batch_from_payload(data)
        if err:
            return jsonify({"error": err}), 400
        student.batch_id = batch.id
        fm = FeeMaster.query.filter_by(academic_year=batch.academic_year, class_id=batch.class_id).first() if batch.class_id else None
        applicable_fee = compute_fee_total(fm) if fm else float(batch.base_fee or 0)
        discount = float(data.get("discount_amount", student.discount_amount or 0))
        student.discount_amount = discount
        student.net_fee = max(applicable_fee - discount, 0)

    student.full_name = (data.get("full_name") or student.full_name).strip()
    student.udise_no = (data.get("udise_no") or "").strip() or None
    student.pen_no = (data.get("pen_no") or "").strip() or None
    student.student_aadhaar = (data.get("student_aadhaar") or "").strip() or None

    student.father_name = (data.get("father_name") or student.father_name).strip()
    student.father_occupation = (data.get("father_occupation") or "").strip() or None
    student.father_aadhaar = (data.get("father_aadhaar") or "").strip() or None

    student.mother_name = (data.get("mother_name") or student.mother_name).strip()
    student.mother_aadhaar = (data.get("mother_aadhaar") or "").strip() or None

    student.phone = (data.get("phone") or student.phone).strip()
    student.email = (data.get("email") or student.email).strip().lower()
    student.address = (data.get("address") or "").strip() or None

    db.session.commit()
    return jsonify({"message": "Student profile updated successfully"}), 200


@academic_bp.route("/students/<int:student_id>/toggle-status", methods=["PATCH"])
@role_required("admin", "user")
def toggle_student_status(student_id):
    student = Student.query.get_or_404(student_id)
    current = True if getattr(student, "is_active", None) is None else bool(student.is_active)
    student.is_active = not current
    db.session.commit()
    status_label = "activated" if student.is_active else "deactivated"
    return jsonify({
        "message": f"Student '{student.full_name}' ({student.admission_no}) {status_label}",
        "is_active": student.is_active
    }), 200


@academic_bp.route("/students/<int:student_id>/promote", methods=["POST"])
@role_required("admin")
def promote_student(student_id):
    source_student = Student.query.get_or_404(student_id)
    source_batch = Batch.query.get_or_404(source_student.batch_id)

    if getattr(source_student, "is_promoted", False):
        return jsonify({"error": "This student record has already been promoted."}), 409

    data = request.get_json() or {}

    target_year = _increment_academic_year(source_batch.academic_year)
    if not target_year:
        return jsonify({"error": f"Cannot auto-increment session '{source_batch.academic_year}'."}), 400

    source_class = SchoolClass.query.get(source_batch.class_id) if source_batch.class_id else None
    source_class_name = source_class.name if source_class else source_batch.name
    target_class_name = _increment_class_name(source_class_name)
    if not target_class_name:
        return jsonify({"error": f"Cannot auto-increment class '{source_class_name}'."}), 400

    target_class = SchoolClass.query.filter(
        db.func.lower(SchoolClass.name) == target_class_name.lower()
    ).first()
    if not target_class:
        return jsonify({
            "error": f"Target class '{target_class_name}' is not created yet for session {target_year}."
        }), 400

    section_id = data.get("section_id")
    if not section_id:
        return jsonify({"error": "Please select a target section."}), 400
    section_id = int(section_id)

    target_section = SchoolSection.query.get(section_id)
    if not target_section:
        return jsonify({"error": "Selected section does not exist."}), 400

    target_batch = Batch.query.filter_by(
        academic_year=target_year,
        class_id=target_class.id,
        section_id=target_section.id,
    ).first()
    if not target_batch:
        return jsonify({
            "error": f"Target batch '{target_class.name} - {target_section.name}' for session {target_year} has not been created yet. Create it in Batches & Classes first."
        }), 400
    if getattr(target_batch, "is_active", True) is False:
        return jsonify({
            "error": f"Target batch '{target_batch.name}' for session {target_year} is inactive."
        }), 400

    target_sess = AcademicSession.query.filter_by(year_label=target_year).first()
    if target_sess and target_sess.is_active is False:
        return jsonify({"error": f"Target academic session '{target_year}' is inactive."}), 400

    fm = FeeMaster.query.filter_by(academic_year=target_year, class_id=target_class.id).first()
    applicable_fee = compute_fee_total(fm) if fm else float(target_batch.base_fee or 0)
    discount = float(source_student.discount_amount or 0)
    net_fee = max(applicable_fee - discount, 0)

    # Keep old credentials active in the previous session & class; flag as promoted
    source_student.is_active = True
    source_student.is_promoted = True
    source_student.promoted_at = datetime.utcnow()

    promoted_student = None
    for attempt in range(3):
        new_adm_no = _build_admission_no(target_batch, offset=attempt)
        promoted_student = Student(
            admission_no=new_adm_no,
            batch_id=target_batch.id,
            full_name=source_student.full_name,
            udise_no=source_student.udise_no,
            pen_no=source_student.pen_no,
            student_aadhaar=source_student.student_aadhaar,
            father_name=source_student.father_name,
            father_occupation=source_student.father_occupation,
            father_aadhaar=source_student.father_aadhaar,
            mother_name=source_student.mother_name,
            mother_aadhaar=source_student.mother_aadhaar,
            phone=source_student.phone,
            email=source_student.email,
            address=source_student.address,
            discount_amount=discount,
            net_fee=net_fee,
            is_active=True,
            is_promoted=False,
        )
        db.session.add(promoted_student)
        try:
            db.session.commit()
            break
        except IntegrityError:
            db.session.rollback()
            source_student = Student.query.get(student_id)
            source_student.is_active = True
            source_student.is_promoted = True
            source_student.promoted_at = datetime.utcnow()
            promoted_student = None
            if attempt == 2:
                return jsonify({"error": "Could not generate a unique promoted admission number."}), 409

    if not promoted_student:
        return jsonify({"error": "Promotion failed."}), 500

    return jsonify({
        "message": f"Promoted {promoted_student.full_name} to {target_year} / {target_batch.name}",
        "id": promoted_student.id,
        "student_id": promoted_student.id,
        "admission_no": promoted_student.admission_no,
        "academic_year": target_year,
        "batch_name": target_batch.name,
    }), 201


# ==========================================
# RECORD MASTER — EXCEL EXPORTS
# ==========================================

@academic_bp.route("/exports/students", methods=["GET"])
@role_required("admin")
def export_students_excel():
    academic_year = (request.args.get("academic_year") or "").strip()
    class_id_raw = (request.args.get("class_id") or "").strip()
    section_id_raw = (request.args.get("section_id") or "").strip()

    if not academic_year:
        return jsonify({"error": "academic_year is required"}), 400

    batch_query = Batch.query.filter_by(academic_year=academic_year)
    if class_id_raw:
        batch_query = batch_query.filter_by(class_id=int(class_id_raw))
    if section_id_raw:
        batch_query = batch_query.filter_by(section_id=int(section_id_raw))

    batches = batch_query.order_by(Batch.name.asc()).all()
    if not batches:
        return jsonify({"error": "No matching classes/sections found for export"}), 404

    batch_ids = [b.id for b in batches]
    students = Student.query.filter(Student.batch_id.in_(batch_ids)).order_by(Student.admission_no.asc()).all()
    student_ids = [s.id for s in students] or [-1]

    class_map = {c.id: c.name for c in SchoolClass.query.all()}
    section_map = {s.id: s.name for s in SchoolSection.query.all()}

    paid_map = {
        row[0]: float(row[1] or 0)
        for row in (
            db.session.query(FeeTransaction.student_id, db.func.coalesce(db.func.sum(FeeTransaction.amount_paid), 0))
            .filter(FeeTransaction.student_id.in_(student_ids))
            .group_by(FeeTransaction.student_id)
            .all()
        )
    }

    tm_map = {t.id: t.destination for t in TransportMaster.query.all()}
    transport_map = {
        st.student_id: {
            "destination": tm_map.get(st.transport_id, ""),
            "fee": float(st.total_transport_fee or 0),
        }
        for st in StudentTransport.query.filter(StudentTransport.student_id.in_(student_ids)).all()
    }

    wb = Workbook()
    default_sheet = wb.active
    used_titles = set()

    headers = [
        "Adm No",
        "Student Name",
        "Academic Year",
        "Class",
        "Section",
        "UDISE No.",
        "PEN No.",
        "Student Aadhaar",
        "Father's Name",
        "Father's Occupation",
        "Father's Aadhaar",
        "Mother's Name",
        "Mother's Aadhaar",
        "Phone",
        "Email",
        "Residential Address",
        "Fee Discount",
        "Net Fee",
        "Paid Fee",
        "Pending Fee",
        "Transport Route",
        "Transport Fee",
        "Status",
        "Promoted",
    ]

    for b in batches:
        sec_label = section_map.get(b.section_id) or "General"
        cls_label = class_map.get(b.class_id) or b.name
        raw_title = f"{cls_label} - {sec_label}" if section_map.get(b.section_id) else b.name
        safe_title = re.sub(r"[\\/*?:\[\]]", "", raw_title)[:31] or f"Sheet_{b.id}"
        base_title = safe_title
        counter = 1
        while safe_title in used_titles:
            suffix = f"_{counter}"
            safe_title = f"{base_title[:31 - len(suffix)]}{suffix}"
            counter += 1
        used_titles.add(safe_title)

        ws = wb.create_sheet(title=safe_title)
        ws.append(headers)

        for s in [st for st in students if st.batch_id == b.id]:
            net_fee = float(s.net_fee or 0)
            paid_fee = paid_map.get(s.id, 0.0)
            pending_fee = max(net_fee - paid_fee, 0.0)
            tr = transport_map.get(s.id, {})
            ws.append([
                s.admission_no,
                s.full_name,
                b.academic_year,
                cls_label,
                sec_label,
                s.udise_no or "",
                s.pen_no or "",
                s.student_aadhaar or "",
                s.father_name or "",
                s.father_occupation or "",
                s.father_aadhaar or "",
                s.mother_name or "",
                s.mother_aadhaar or "",
                s.phone or "",
                s.email or "",
                s.address or "",
                float(s.discount_amount or 0),
                net_fee,
                paid_fee,
                pending_fee,
                tr.get("destination", ""),
                tr.get("fee", 0.0),
                "Active" if getattr(s, "is_active", True) else "Inactive",
                "Yes" if getattr(s, "is_promoted", False) else "No",
            ])

    wb.remove(default_sheet)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    filename = f"Record_Master_{academic_year}"
    if class_id_raw:
        filename += f"_Class_{class_id_raw}"
    if section_id_raw:
        filename += f"_Sec_{section_id_raw}"
    filename += ".xlsx"

    return send_file(
        buf,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# ==========================================
# SCHOOL PROFILE
# ==========================================

@academic_bp.route("/school-profile", methods=["GET", "POST", "PUT"])
def handle_school_profile():
    try:
        if request.method == "GET":
            profile = SchoolProfile.query.first()
            if not profile:
                return jsonify({
                    "school_name": "EduFlow CRM",
                    "tagline": "",
                    "address": "",
                    "logo_url": ""
                }), 200
            return jsonify({
                "school_name": profile.school_name,
                "tagline": profile.tagline or "",
                "address": profile.address or "",
                "logo_url": profile.logo_url or ""
            }), 200

        verify_jwt_in_request()
        claims = get_jwt() or {}
        if claims.get("role") != "admin":
            return jsonify({"error": "Only Admin can update school profile"}), 403

        if request.content_type and "multipart/form-data" in request.content_type:
            school_name = (request.form.get("school_name") or "").strip()
            tagline = (request.form.get("tagline") or "").strip()
            address = (request.form.get("address") or "").strip()
            file = request.files.get("logo")
        else:
            data = request.get_json(silent=True) or {}
            school_name = (data.get("school_name") or "").strip()
            tagline = (data.get("tagline") or "").strip()
            address = (data.get("address") or "").strip()
            file = None

        if not school_name:
            return jsonify({"error": "School name is required"}), 400

        profile = SchoolProfile.query.first()
        if not profile:
            profile = SchoolProfile(school_name=school_name, tagline=tagline, address=address)
            db.session.add(profile)
        else:
            profile.school_name = school_name
            profile.tagline = tagline
            profile.address = address

        if file and file.filename:
            ext = os.path.splitext(secure_filename(file.filename))[1].lower()
            if ext not in ALLOWED_LOGO_EXTENSIONS:
                return jsonify({"error": "Only PNG, JPG, WEBP, or SVG images allowed"}), 400

            os.makedirs(FRONTEND_UPLOADS, exist_ok=True)
            filename = f"school_logo{ext}"
            file.save(os.path.join(FRONTEND_UPLOADS, filename))
            profile.logo_url = f"/uploads/{filename}?v={uuid.uuid4().hex[:6]}"

        db.session.commit()
        return jsonify({
            "message": "School branding updated across all portals",
            "school_name": profile.school_name,
            "tagline": profile.tagline or "",
            "address": profile.address or "",
            "logo_url": profile.logo_url or ""
        }), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500
