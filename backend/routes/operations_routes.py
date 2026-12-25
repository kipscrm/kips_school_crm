import re
from datetime import datetime, date
from flask import Blueprint, request, jsonify
from flask_jwt_extended import get_jwt, get_jwt_identity
from models import (
    db, Student, Batch, Subject, Attendance, TestMark, Notice, Exam,
    ClassTeacher, SchoolProfile, StudentResult
)
from decorators import role_required

operations_bp = Blueprint("operations", __name__)


def _can_access_student_result(student):
    claims = get_jwt()
    role = claims.get("role")
    if role == "admin":
        return True
    if role == "staff":
        staff_id = int(get_jwt_identity())
        return ClassTeacher.query.filter_by(staff_id=staff_id, batch_id=student.batch_id).first() is not None
    return False


def _classify_exam_slot(exam_name):
    norm = re.sub(r"[^a-z0-9]", "", (exam_name or "").lower())
    if norm in ("fa1", "faist", "fa1st", "unit1", "unittest1"):
        return "fa1"
    if norm in ("fa2", "faii", "fa2nd", "unit2", "unittest2"):
        return "fa2"
    if norm in ("sa1", "saist", "sa1st", "halfyearly", "midterm", "term1"):
        return "sa1"
    if norm in ("fa3", "faiii", "faiiird", "fa3rd", "unit3", "unittest3"):
        return "fa3"
    if norm in ("fa4", "faiv", "faivth", "fa4th", "unit4", "unittest4"):
        return "fa4"
    if norm in ("sa2", "saii", "saiind", "sa2nd", "annual", "final", "finalexam", "term2"):
        return "sa2"
    return None


# ==========================================
# DAILY ATTENDANCE
# ==========================================

@operations_bp.route("/attendance", methods=["GET", "POST"])
@role_required("admin", "staff")
def handle_attendance():
    if request.method == "POST":
        data = request.get_json() or {}
        date_str = (data.get("date") or "").strip()
        records = data.get("records") or []

        if not date_str or not records:
            return jsonify({"error": "Date and attendance records are required"}), 400

        try:
            att_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            return jsonify({"error": "Invalid date format. Expected YYYY-MM-DD"}), 400

        staff_id = int(get_jwt_identity())

        for rec in records:
            student_id = int(rec["student_id"])
            status = (rec.get("status") or "Present").strip()

            existing = Attendance.query.filter_by(student_id=student_id, date=att_date).first()
            if existing:
                existing.status = status
                existing.marked_by = staff_id
            else:
                db.session.add(Attendance(
                    student_id=student_id,
                    date=att_date,
                    status=status,
                    marked_by=staff_id
                ))

        db.session.commit()
        return jsonify({"message": f"Attendance saved for {len(records)} student(s)"}), 201

    batch_id = request.args.get("batch_id", type=int)
    date_str = (request.args.get("date") or "").strip()

    query = Attendance.query
    if batch_id:
        s_ids = [s.id for s in Student.query.filter_by(batch_id=batch_id).all()]
        query = query.filter(Attendance.student_id.in_(s_ids or [-1]))
    if date_str:
        try:
            att_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            query = query.filter(Attendance.date == att_date)
        except ValueError:
            pass

    rows = query.order_by(Attendance.id.desc()).all()
    return jsonify([{
        "id": r.id,
        "student_id": r.student_id,
        "date": r.date.isoformat() if r.date else "",
        "status": r.status
    } for r in rows]), 200


# ==========================================
# EXAM & TEST MARKS (GET + UPSERT POST)
# ==========================================

@operations_bp.route("/marks", methods=["GET", "POST"])
@role_required("admin", "staff")
def handle_marks():
    if request.method == "POST":
        data = request.get_json() or {}
        student_id = int(data.get("student_id") or 0)
        subject_id = data.get("subject_id")
        subject_name = (data.get("subject_name") or "").strip()
        exam_name = (data.get("exam_name") or "").strip()
        marks_obtained = float(data.get("marks_obtained") or 0)
        max_marks = float(data.get("max_marks") or 0)

        subj_obj = None
        if subject_id:
            subj_obj = Subject.query.get(int(subject_id))
        if not subj_obj and subject_name:
            subj_obj = Subject.query.filter(
                db.func.lower(Subject.subject_name) == subject_name.lower()
            ).first()

        if not student_id or not subj_obj or not exam_name:
            return jsonify({"error": "Student, subject, and exam name are required"}), 400

        exam_obj = Exam.query.filter(db.func.lower(Exam.name) == exam_name.lower()).first()
        if exam_obj:
            if not exam_obj.is_active and get_jwt().get("role") == "staff":
                return jsonify({"error": f"Exam '{exam_obj.name}' is currently inactive"}), 403
            max_marks = float(exam_obj.max_marks or max_marks)

        if max_marks <= 0:
            return jsonify({"error": "Maximum marks must be greater than 0"}), 400
        if marks_obtained < 0 or marks_obtained > max_marks:
            return jsonify({"error": f"Marks obtained must be between 0 and {max_marks}"}), 400

        staff_id = int(get_jwt_identity())

        existing = TestMark.query.filter_by(
            student_id=student_id,
            subject_id=subj_obj.id,
            exam_name=exam_name
        ).first()

        if existing:
            existing.marks_obtained = marks_obtained
            existing.max_marks = max_marks
            existing.recorded_by = staff_id
        else:
            db.session.add(TestMark(
                student_id=student_id,
                subject_id=subj_obj.id,
                exam_name=exam_name,
                marks_obtained=marks_obtained,
                max_marks=max_marks,
                recorded_by=staff_id
            ))

        db.session.commit()
        return jsonify({"message": "Marks recorded successfully"}), 201

    batch_id = request.args.get("batch_id", type=int)
    subject_id = request.args.get("subject_id", type=int)
    exam_name = (request.args.get("exam_name") or "").strip()

    query = TestMark.query
    if subject_id:
        query = query.filter(TestMark.subject_id == subject_id)
    if exam_name:
        query = query.filter(TestMark.exam_name == exam_name)
    if batch_id:
        s_ids = [s.id for s in Student.query.filter_by(batch_id=batch_id).all()]
        query = query.filter(TestMark.student_id.in_(s_ids or [-1]))

    records = query.order_by(TestMark.id.desc()).all()
    return jsonify([{
        "id": r.id,
        "student_id": r.student_id,
        "subject_id": r.subject_id,
        "exam_name": r.exam_name,
        "marks_obtained": float(r.marks_obtained),
        "max_marks": float(r.max_marks)
    } for r in records]), 200


# ==========================================
# STUDENT PROGRESS REPORT / RESULT CARD
# ==========================================

@operations_bp.route("/results/student/<int:student_id>", methods=["GET", "POST"])
@role_required("admin", "staff")
def handle_student_result(student_id):
    student = Student.query.get_or_404(student_id)
    if not _can_access_student_result(student):
        return jsonify({
            "error": "Access denied: Only Admin or the assigned Class Teacher can view/edit this result."
        }), 403

    meta = StudentResult.query.filter_by(student_id=student.id).first()
    if not meta:
        meta = StudentResult(student_id=student.id)
        db.session.add(meta)
        db.session.commit()

    if request.method == "POST":
        data = request.get_json() or {}
        meta.character_remark = (data.get("character_remark") or "Good").strip()
        meta.discipline_remark = (data.get("discipline_remark") or "Good").strip()
        meta.promoted_to = (data.get("promoted_to") or "").strip()
        meta.rank_term1 = (data.get("rank_term1") or "").strip()
        meta.rank_term2 = (data.get("rank_term2") or "").strip()
        meta.overall_rank = (data.get("overall_rank") or "").strip()
        meta.remark_term1 = (data.get("remark_term1") or "Good").strip()
        meta.remark_term2 = (data.get("remark_term2") or "Good").strip()
        meta.checked_by = (data.get("checked_by") or "").strip()
        db.session.commit()
        return jsonify({"message": "Result remarks & details saved successfully"}), 200

    batch = Batch.query.get(student.batch_id)
    profile = SchoolProfile.query.first()
    subjects = Subject.query.order_by(Subject.id.asc()).all()
    marks = TestMark.query.filter_by(student_id=student.id).all()

    slot_max = {"fa1": 20.0, "fa2": 20.0, "sa1": 60.0, "fa3": 20.0, "fa4": 20.0, "sa2": 60.0}
    all_exams = Exam.query.order_by(Exam.id.asc()).all()
    student_year = (batch.academic_year or "").strip().lower() if batch else ""

    for ex in all_exams:
        s_key = _classify_exam_slot(ex.name)
        if s_key and ex.max_marks is not None and float(ex.max_marks) > 0:
            if not ex.academic_year or ex.academic_year.strip().lower() != student_year:
                slot_max[s_key] = float(ex.max_marks)

    for ex in all_exams:
        s_key = _classify_exam_slot(ex.name)
        if s_key and ex.max_marks is not None and float(ex.max_marks) > 0:
            if ex.academic_year and ex.academic_year.strip().lower() == student_year:
                slot_max[s_key] = float(ex.max_marks)

    marks_by_subj = {}
    for m in marks:
        s_key = _classify_exam_slot(m.exam_name)
        if not s_key:
            continue
        marks_by_subj.setdefault(m.subject_id, {})[s_key] = float(m.marks_obtained or 0)

    att_rows = Attendance.query.filter_by(student_id=student.id).all()
    total_days = len(att_rows)
    present_days = sum(1 for a in att_rows if (a.status or "").lower() == "present")
    att_pct = round((present_days / total_days) * 100, 1) if total_days > 0 else 0.0

    rows = []
    totals = {
        "fa1": 0.0, "fa2": 0.0, "sa1": 0.0, "t1_mm": 0.0, "t1_mo": 0.0,
        "fa3": 0.0, "fa4": 0.0, "sa2": 0.0, "t2_mm": 0.0, "t2_mo": 0.0,
        "grand_mm": 0.0, "grand_mo": 0.0
    }

    t1_unit_mm = slot_max["fa1"] + slot_max["fa2"] + slot_max["sa1"]
    t2_unit_mm = slot_max["fa3"] + slot_max["fa4"] + slot_max["sa2"]
    grand_unit_mm = t1_unit_mm + t2_unit_mm

    for idx, subj in enumerate(subjects, start=1):
        sm = marks_by_subj.get(subj.id, {})
        fa1 = sm.get("fa1")
        fa2 = sm.get("fa2")
        sa1 = sm.get("sa1")
        fa3 = sm.get("fa3")
        fa4 = sm.get("fa4")
        sa2 = sm.get("sa2")

        t1_mo = (fa1 or 0.0) + (fa2 or 0.0) + (sa1 or 0.0)
        t2_mo = (fa3 or 0.0) + (fa4 or 0.0) + (sa2 or 0.0)
        g_mo = t1_mo + t2_mo

        rows.append({
            "sno": idx,
            "subject_id": subj.id,
            "subject_name": subj.subject_name,
            "fa1": fa1, "fa2": fa2, "sa1": sa1,
            "t1_mm": t1_unit_mm, "t1_mo": t1_mo,
            "fa3": fa3, "fa4": fa4, "sa2": sa2,
            "t2_mm": t2_unit_mm, "t2_mo": t2_mo,
            "grand_mm": grand_unit_mm, "grand_mo": g_mo
        })

        totals["fa1"] += (fa1 or 0.0)
        totals["fa2"] += (fa2 or 0.0)
        totals["sa1"] += (sa1 or 0.0)
        totals["t1_mm"] += t1_unit_mm
        totals["t1_mo"] += t1_mo
        totals["fa3"] += (fa3 or 0.0)
        totals["fa4"] += (fa4 or 0.0)
        totals["sa2"] += (sa2 or 0.0)
        totals["t2_mm"] += t2_unit_mm
        totals["t2_mo"] += t2_mo
        totals["grand_mm"] += grand_unit_mm
        totals["grand_mo"] += g_mo

    overall_pct = round((totals["grand_mo"] / totals["grand_mm"]) * 100, 2) if totals["grand_mm"] > 0 else 0.0
    t1_pct = round((totals["t1_mo"] / totals["t1_mm"]) * 100, 2) if totals["t1_mm"] > 0 else 0.0
    t2_pct = round((totals["t2_mo"] / totals["t2_mm"]) * 100, 2) if totals["t2_mm"] > 0 else 0.0
    result_status = "Pass" if overall_pct >= 33.0 else "Fail"

    return jsonify({
        "school": {
            "school_name": profile.school_name if profile else "EduFlow CRM",
            "tagline": profile.tagline if profile else "",
            "address": profile.address if profile else "",
            "logo_url": profile.logo_url if profile else ""
        },
        "student": {
            "id": student.id,
            "admission_no": student.admission_no,
            "full_name": student.full_name,
            "father_name": student.father_name,
            "mother_name": student.mother_name,
            "address": student.address or "",
            "batch_name": batch.name if batch else "",
            "academic_year": batch.academic_year if batch else ""
        },
        "slot_max": slot_max,
        "rows": rows,
        "totals": totals,
        "summary": {
            "attendance_pct": att_pct,
            "t1_pct": t1_pct,
            "t2_pct": t2_pct,
            "overall_pct": overall_pct,
            "result_status": result_status
        },
        "meta": {
            "character_remark": meta.character_remark or "Good",
            "discipline_remark": meta.discipline_remark or "Good",
            "promoted_to": meta.promoted_to or "",
            "rank_term1": meta.rank_term1 or "",
            "rank_term2": meta.rank_term2 or "",
            "overall_rank": meta.overall_rank or "",
            "remark_term1": meta.remark_term1 or "Good",
            "remark_term2": meta.remark_term2 or "Good",
            "checked_by": meta.checked_by or ""
        }
    }), 200


# ==========================================
# NOTICE BOARD
# ==========================================

@operations_bp.route("/notices", methods=["GET", "POST"])
@role_required("admin", "staff", "user")
def handle_notices():
    if request.method == "POST":
        if get_jwt().get("role") != "admin":
            return jsonify({"error": "Only Admin can publish notices"}), 403
        data = request.get_json() or {}
        title = (data.get("title") or "").strip()
        body = (data.get("body") or "").strip()
        target = (data.get("target_audience") or "All Staff & Students").strip()

        if not title or not body:
            return jsonify({"error": "Notice title and body are required"}), 400

        poster_id = int(get_jwt_identity())
        notice = Notice(
            title=title,
            body=body,
            target_audience=target,
            posted_by=poster_id,
            created_at=datetime.utcnow()
        )
        db.session.add(notice)
        db.session.commit()
        return jsonify({"message": "Notice published", "id": notice.id}), 201

    notices = Notice.query.order_by(Notice.id.desc()).all()
    return jsonify([{
        "id": n.id,
        "title": n.title,
        "body": n.body,
        "target_audience": n.target_audience,
        "date": n.created_at.strftime("%d-%m-%Y") if n.created_at else date.today().strftime("%d-%m-%Y")
    } for n in notices]), 200
