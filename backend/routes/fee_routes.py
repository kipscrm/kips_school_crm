from datetime import date, datetime
import uuid
from flask import Blueprint, request, jsonify
from flask_jwt_extended import get_jwt_identity
from models import (
    db, Student, Batch, FeeTransaction, SchoolProfile,
    FeeMaster, StudentTransport, TransportMaster
)
from decorators import role_required

fee_bp = Blueprint("fees", __name__)


def _parse_date(val):
    if not val:
        return date.today()
    if isinstance(val, date):
        return val
    try:
        return datetime.strptime(str(val).strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return date.today()


def _get_student_fee_master(student, batch):
    if not batch or not batch.class_id:
        return None
    return FeeMaster.query.filter_by(
        academic_year=batch.academic_year,
        class_id=batch.class_id
    ).first()


def _compute_fee_breakdown(student, batch):
    fm = _get_student_fee_master(student, batch)
    admission_discount = float(student.discount_amount or 0)

    txns = FeeTransaction.query.filter_by(student_id=student.id).order_by(FeeTransaction.id.desc()).all()
    paid_admission = sum(float(t.admission_paid or 0) for t in txns)
    paid_monthly = sum(float(t.monthly_paid or 0) for t in txns)
    paid_exam = sum(float(t.exam_paid or 0) for t in txns)
    paid_other = sum(float(t.other_paid or 0) for t in txns)
    paid_transport = sum(float(t.transport_paid or 0) for t in txns)
    extra_discount = sum(float(t.discount_given or 0) for t in txns)

    total_paid = sum(float(t.amount_paid or 0) for t in txns)
    if total_paid == 0 and (paid_admission + paid_monthly + paid_exam + paid_other + paid_transport) > 0:
        total_paid = paid_admission + paid_monthly + paid_exam + paid_other + paid_transport

    total_tuition_discount = round(admission_discount + extra_discount, 2)

    if fm and fm.is_active:
        admission_fee = float(fm.admission_fee or 0)
        monthly_rate = float(fm.monthly_fee or 0)
        raw_annual_monthly_fee = round(monthly_rate * 12.0, 2)
        exam_fee = float(fm.exam_fee or 0)
        other_fee = float(fm.other_fee or 0)

        annual_monthly_fee = max(round(raw_annual_monthly_fee - total_tuition_discount, 2), 0.0)
        gross_academic = round(admission_fee + raw_annual_monthly_fee + exam_fee + other_fee, 2)
        net_academic_fee = max(round(admission_fee + annual_monthly_fee + exam_fee + other_fee, 2), 0.0)
    else:
        admission_fee = 0.0
        monthly_rate = 0.0
        raw_annual_monthly_fee = max(float(student.net_fee or 0), 0.0)
        exam_fee = 0.0
        other_fee = 0.0
        annual_monthly_fee = max(round(raw_annual_monthly_fee - extra_discount, 2), 0.0)
        gross_academic = round(raw_annual_monthly_fee + admission_discount, 2)
        net_academic_fee = annual_monthly_fee

    st_transport = StudentTransport.query.filter_by(student_id=student.id).first()
    tm = TransportMaster.query.get(st_transport.transport_id) if st_transport else None
    transport_fee = float(st_transport.total_transport_fee or 0) if st_transport else 0.0
    transport_destination = tm.destination if tm else None
    transport_months = (
        [m.strip() for m in (st_transport.selected_months or "").split(",") if m.strip()]
        if st_transport else []
    )

    grand_total_fee = round(net_academic_fee + transport_fee, 2)
    pending_balance = max(round(grand_total_fee - total_paid, 2), 0.0)

    return {
        "admission_fee": admission_fee,
        "monthly_rate": monthly_rate,
        "raw_annual_monthly_fee": raw_annual_monthly_fee,
        "annual_monthly_fee": annual_monthly_fee,
        "exam_fee": exam_fee,
        "other_fee": other_fee,
        "discount_amount": admission_discount,
        "extra_discount": round(extra_discount, 2),
        "total_tuition_discount": total_tuition_discount,
        "net_academic_fee": net_academic_fee,
        "transport_assigned": bool(st_transport),
        "transport_destination": transport_destination,
        "transport_months": transport_months,
        "transport_fee": transport_fee,
        "grand_total_fee": grand_total_fee,
        "paid_admission": round(paid_admission, 2),
        "paid_monthly": round(paid_monthly, 2),
        "paid_exam": round(paid_exam, 2),
        "paid_other": round(paid_other, 2),
        "paid_transport": round(paid_transport, 2),
        "total_paid": round(total_paid, 2),
        "pending_balance": pending_balance,
        "pending_admission": max(round(admission_fee - paid_admission, 2), 0.0),
        "pending_monthly": max(round(annual_monthly_fee - paid_monthly, 2), 0.0),
        "pending_exam": max(round(exam_fee - paid_exam, 2), 0.0),
        "pending_other": max(round(other_fee - paid_other, 2), 0.0),
        "pending_transport": max(round(transport_fee - paid_transport, 2), 0.0),
        "transactions": txns,
    }


@fee_bp.route("/ledger", methods=["GET"])
@role_required("admin", "staff", "user")
def get_fee_ledger():
    students = Student.query.order_by(Student.id.desc()).all()
    batches = {b.id: b for b in Batch.query.all()}
    fee_masters = {
        (fm.academic_year, fm.class_id): fm
        for fm in FeeMaster.query.filter_by(is_active=True).all()
    }
    txns = FeeTransaction.query.all()

    paid_by_student = {}
    discount_by_student = {}
    for t in txns:
        paid_by_student[t.student_id] = paid_by_student.get(t.student_id, 0.0) + float(t.amount_paid or 0)
        discount_by_student[t.student_id] = discount_by_student.get(t.student_id, 0.0) + float(t.discount_given or 0)

    transport_by_student = {
        st.student_id: float(st.total_transport_fee or 0)
        for st in StudentTransport.query.all()
    }

    ledger_rows = []
    total_collected = 0.0
    total_pending = 0.0
    batch_totals = {}

    for s in students:
        b = batches.get(s.batch_id)
        fm = fee_masters.get((b.academic_year, b.class_id)) if b else None
        extra_discount = round(discount_by_student.get(s.id, 0.0), 2)
        admission_discount = float(s.discount_amount or 0)

        if fm:
            gross_academic = (
                float(fm.admission_fee or 0)
                + float(fm.monthly_fee or 0) * 12.0
                + float(fm.exam_fee or 0)
                + float(fm.other_fee or 0)
            )
            academic_net = max(round(gross_academic - admission_discount - extra_discount, 2), 0.0)
        else:
            academic_net = max(round(float(s.net_fee or 0) - extra_discount, 2), 0.0)

        transport_fee = transport_by_student.get(s.id, 0.0)
        net_fee = round(academic_net + transport_fee, 2)
        paid = round(paid_by_student.get(s.id, 0.0), 2)
        pending = max(round(net_fee - paid, 2), 0.0)

        total_collected += paid
        total_pending += pending

        batch_label = f"{b.name} ({b.academic_year})" if b else "Unassigned"
        if batch_label not in batch_totals:
            batch_totals[batch_label] = {"batch": batch_label, "collected": 0.0, "pending": 0.0}
        batch_totals[batch_label]["collected"] += paid
        batch_totals[batch_label]["pending"] += pending

        if net_fee > 0 and paid >= net_fee:
            status = "Paid"
        elif paid > 0:
            status = "Partial"
        else:
            status = "Pending"

        is_active = True if getattr(s, "is_active", None) is None else bool(s.is_active)
        is_promoted = bool(getattr(s, "is_promoted", False))

        ledger_rows.append({
            "student_id": s.id,
            "admission_no": s.admission_no,
            "full_name": s.full_name,
            "batch_id": s.batch_id,
            "batch": batch_label,
            "academic_year": b.academic_year if b else "",
            "class_id": b.class_id if b else None,
            "section_id": b.section_id if b else None,
            "father_name": s.father_name or "",
            "phone": s.phone,
            "academic_fee": academic_net,
            "transport_fee": transport_fee,
            "net_fee": net_fee,
            "paid": paid,
            "discount_given": extra_discount,
            "pending": pending,
            "status": status,
            "is_active": is_active,
            "is_promoted": is_promoted,
        })

    return jsonify({
        "kpis": {
            "total_students": len(students),
            "total_collected": round(total_collected, 2),
            "total_pending": round(total_pending, 2),
            "total_batches": len(batches),
            "total_subjects": 0,
        },
        "batch_chart": list(batch_totals.values()),
        "students": ledger_rows,
    }), 200


@fee_bp.route("/student/<int:student_id>", methods=["GET"])
@fee_bp.route("/student/<int:student_id>/summary", methods=["GET"])
@role_required("admin", "staff", "user")
def get_student_fee_summary(student_id):
    student = Student.query.get_or_404(student_id)
    batch = Batch.query.get(student.batch_id)
    info = _compute_fee_breakdown(student, batch)

    txns_json = [{
        "id": t.id,
        "receipt_no": t.receipt_no,
        "fee_month": t.fee_month,
        "admission_paid": float(t.admission_paid or 0),
        "monthly_paid": float(t.monthly_paid or 0),
        "exam_paid": float(t.exam_paid or 0),
        "other_paid": float(t.other_paid or 0),
        "transport_paid": float(t.transport_paid or 0),
        "discount_given": float(t.discount_given or 0),
        "amount_paid": float(t.amount_paid or 0),
        "payment_mode": t.payment_mode,
        "collected_by": t.collected_by,
        "paid_date": t.paid_date.isoformat() if t.paid_date else (t.created_at.strftime("%Y-%m-%d") if t.created_at else ""),
        "date_str": t.paid_date.isoformat() if t.paid_date else (t.created_at.strftime("%Y-%m-%d") if t.created_at else ""),
    } for t in info["transactions"]]

    breakdown = {k: v for k, v in info.items() if k != "transactions"}
    components = {
        "admission": {
            "total": info["admission_fee"],
            "paid": info["paid_admission"],
            "remaining": info["pending_admission"],
        },
        "monthly": {
            "total": info["annual_monthly_fee"],
            "raw_total": info["raw_annual_monthly_fee"],
            "paid": info["paid_monthly"],
            "remaining": info["pending_monthly"],
            "monthly_rate": info["monthly_rate"],
        },
        "exam": {
            "total": info["exam_fee"],
            "paid": info["paid_exam"],
            "remaining": info["pending_exam"],
        },
        "other": {
            "total": info["other_fee"],
            "paid": info["paid_other"],
            "remaining": info["pending_other"],
        },
        "transport": {
            "total": info["transport_fee"],
            "paid": info["paid_transport"],
            "remaining": info["pending_transport"],
            "monthly_rate": info["monthly_rate"],
            "selected_months": info["transport_months"],
        },
    }
    summary = {
        "gross_total": round(breakdown["net_academic_fee"] + breakdown["transport_fee"], 2),
        "total_discount": round(breakdown["discount_amount"] + breakdown["extra_discount"], 2),
        "cumulative_paid": breakdown["total_paid"],
        "cumulative_remaining": breakdown["pending_balance"],
    }

    return jsonify({
        "student": {
            "id": student.id,
            "admission_no": student.admission_no,
            "full_name": student.full_name,
            "father_name": student.father_name,
            "mother_name": student.mother_name,
            "phone": student.phone,
            "email": student.email,
            "address": student.address or "",
            "batch_id": batch.id if batch else None,
            "batch_name": batch.name if batch else "N/A",
            "academic_year": batch.academic_year if batch else "",
            "is_active": True if getattr(student, "is_active", None) is None else bool(student.is_active),
            "is_promoted": bool(getattr(student, "is_promoted", False)),
        },
        "breakdown": breakdown,
        "components": components,
        "summary": summary,
        "transactions": txns_json,
    }), 200


@fee_bp.route("/collect", methods=["POST"])
@role_required("admin", "user")
def collect_fee():
    data = request.get_json() or {}
    student_id = data.get("student_id")
    if not student_id:
        return jsonify({"error": "student_id is required"}), 400

    student = Student.query.get_or_404(int(student_id))
    batch = Batch.query.get(student.batch_id)
    info = _compute_fee_breakdown(student, batch)

    admission_paid = float(data.get("admission_paid") or 0)
    monthly_paid = float(data.get("monthly_paid") or 0)
    exam_paid = float(data.get("exam_paid") or 0)
    other_paid = float(data.get("other_paid") or 0)
    transport_paid = float(data.get("transport_paid") or 0)
    discount_given = float(data.get("discount_given") or 0)

    if any(v < 0 for v in (admission_paid, monthly_paid, exam_paid, other_paid, transport_paid, discount_given)):
        return jsonify({"error": "Fee amounts and discounts cannot be negative"}), 400

    component_caps = [
        ("Admission Fee", admission_paid, info["pending_admission"]),
        ("Monthly Fee", monthly_paid, info["pending_monthly"]),
        ("Exam Fee", exam_paid, info["pending_exam"]),
        ("Other Fee", other_paid, info["pending_other"]),
        ("Transport Fee", transport_paid, info["pending_transport"]),
    ]
    for label, val, cap in component_caps:
        if val > cap + 0.01:
            return jsonify({
                "error": f"{label} (₹{val:,.2f}) exceeds remaining balance (₹{cap:,.2f})"
            }), 400

    heads_sum = round(admission_paid + monthly_paid + exam_paid + other_paid + transport_paid, 2)
    amount_paid = float(data.get("amount_paid") if data.get("amount_paid") is not None else heads_sum)

    if amount_paid <= 0 and discount_given <= 0:
        return jsonify({"error": "Enter a valid fee amount to collect"}), 400

    if discount_given > heads_sum + 0.01:
        return jsonify({
            "error": f"Discount (₹{discount_given:,.2f}) cannot exceed fee amount (₹{heads_sum:,.2f})"
        }), 400

    if amount_paid > info["pending_balance"] + 0.01:
        return jsonify({
            "error": f"Amount (₹{amount_paid:,.2f}) exceeds pending balance (₹{info['pending_balance']:,.2f})"
        }), 400

    receipt_no = f"RCP-{date.today().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    paid_date = _parse_date(data.get("paid_date"))
    payment_mode = (data.get("payment_mode") or "Cash").strip()
    fee_month = (data.get("fee_month") or "General").strip()

    collector_name = "Admin"
    try:
        uid = int(get_jwt_identity())
        from models import User
        u = User.query.get(uid)
        if u:
            collector_name = u.name
    except Exception:
        pass

    txn = FeeTransaction(
        receipt_no=receipt_no,
        student_id=student.id,
        fee_month=fee_month,
        admission_paid=admission_paid,
        monthly_paid=monthly_paid,
        exam_paid=exam_paid,
        other_paid=other_paid,
        transport_paid=transport_paid,
        discount_given=discount_given,
        amount_paid=amount_paid,
        payment_mode=payment_mode,
        collected_by=collector_name,
        paid_date=paid_date,
    )
    db.session.add(txn)
    db.session.commit()

    updated_info = _compute_fee_breakdown(student, batch)
    return jsonify({
        "message": "Fee collected successfully",
        "receipt_no": receipt_no,
        "transaction_id": txn.id,
        "amount_paid": amount_paid,
        "pending_balance": updated_info["pending_balance"],
    }), 201


@fee_bp.route("/receipt/<int:txn_id>", methods=["GET"])
@role_required("admin", "staff", "user")
def get_fee_receipt(txn_id):
    txn = FeeTransaction.query.get_or_404(txn_id)
    student = Student.query.get_or_404(txn.student_id)
    batch = Batch.query.get(student.batch_id)
    profile = SchoolProfile.query.first()
    info = _compute_fee_breakdown(student, batch)

    return jsonify({
        "school": {
            "school_name": profile.school_name if profile else "EduFlow CRM",
            "tagline": profile.tagline if profile else "",
            "address": profile.address if profile else "",
            "logo_url": profile.logo_url if profile else "",
        },
        "receipt": {
            "id": txn.id,
            "receipt_no": txn.receipt_no,
            "fee_month": txn.fee_month,
            "admission_paid": float(txn.admission_paid or 0),
            "monthly_paid": float(txn.monthly_paid or 0),
            "exam_paid": float(txn.exam_paid or 0),
            "other_paid": float(txn.other_paid or 0),
            "transport_paid": float(txn.transport_paid or 0),
            "discount_given": float(txn.discount_given or 0),
            "amount_paid": float(txn.amount_paid or 0),
            "payment_mode": txn.payment_mode,
            "collected_by": txn.collected_by,
            "paid_date": txn.paid_date.isoformat() if txn.paid_date else txn.created_at.strftime("%Y-%m-%d"),
        },
        "student": {
            "id": student.id,
            "admission_no": student.admission_no,
            "full_name": student.full_name,
            "father_name": student.father_name,
            "mother_name": student.mother_name,
            "phone": student.phone,
            "batch_name": batch.name if batch else "N/A",
            "academic_year": batch.academic_year if batch else "",
        },
        "summary": {
            "grand_total_fee": info["grand_total_fee"],
            "total_paid": info["total_paid"],
            "pending_balance": info["pending_balance"],
            "transport_destination": info["transport_destination"],
        },
    }), 200
