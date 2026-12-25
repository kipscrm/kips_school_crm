from datetime import datetime
from werkzeug.security import generate_password_hash, check_password_hash
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

# Many-to-many association between created classes (batches) and Subject Master
batch_subjects = db.Table(
    "batch_subjects",
    db.Column(
        "batch_id",
        db.Integer,
        db.ForeignKey("batches.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    db.Column(
        "subject_id",
        db.Integer,
        db.ForeignKey("subjects.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)

# Many-to-many association between teachers (users with role='staff') and classes they teach
staff_teaching_batches = db.Table(
    "staff_teaching_batches",
    db.Column(
        "staff_id",
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    db.Column(
        "batch_id",
        db.Integer,
        db.ForeignKey("batches.id", ondelete="CASCADE"),
        primary_key=True,
    ),
)


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(160), unique=True, nullable=False, index=True)
    phone = db.Column(db.String(30), nullable=False, default="0000000000")
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(30), nullable=False, default="staff")  # admin, staff, user, parent
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    teaching_batches = db.relationship(
        "Batch",
        secondary=staff_teaching_batches,
        lazy="subquery",
        backref=db.backref("teaching_staff", lazy=True),
    )

    def set_password(self, raw_password):
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password):
        return check_password_hash(self.password_hash, raw_password)


class AcademicSession(db.Model):
    __tablename__ = "academic_sessions"

    id = db.Column(db.Integer, primary_key=True)
    year_label = db.Column(db.String(20), unique=True, nullable=False)  # e.g., 2024-25, 2026-27
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class SchoolClass(db.Model):
    __tablename__ = "school_classes"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    base_fee = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    fee_frequency = db.Column(db.String(20), nullable=False, default="monthly")


class SchoolSection(db.Model):
    __tablename__ = "school_sections"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(20), unique=True, nullable=False)  # A, B, C...
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class Batch(db.Model):
    __tablename__ = "batches"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    academic_year = db.Column(db.String(20), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("school_classes.id"), nullable=True)
    section_id = db.Column(db.Integer, db.ForeignKey("school_sections.id"), nullable=True)
    base_fee = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    fee_frequency = db.Column(db.String(20), nullable=False, default="monthly")
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    school_class = db.relationship("SchoolClass", lazy="joined")
    section = db.relationship("SchoolSection", lazy="joined")
    subjects = db.relationship(
        "Subject",
        secondary=batch_subjects,
        lazy="subquery",
        backref=db.backref("batches", lazy=True),
    )


class Subject(db.Model):
    __tablename__ = "subjects"

    id = db.Column(db.Integer, primary_key=True)
    subject_name = db.Column(db.String(120), unique=True, nullable=False)
    is_optional = db.Column(db.Boolean, nullable=False, default=False)
    staff_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)


class ClassTeacher(db.Model):
    __tablename__ = "class_teachers"

    id = db.Column(db.Integer, primary_key=True)
    staff_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    batch_id = db.Column(db.Integer, db.ForeignKey("batches.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (db.UniqueConstraint("staff_id", "batch_id", name="uq_staff_batch"),)


class Exam(db.Model):
    __tablename__ = "exams"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    academic_year = db.Column(db.String(20), nullable=True)
    max_marks = db.Column(db.Numeric(8, 2), nullable=False, default=20.00)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class Student(db.Model):
    __tablename__ = "students"

    id = db.Column(db.Integer, primary_key=True)
    admission_no = db.Column(db.String(40), unique=True, nullable=False, index=True)
    batch_id = db.Column(db.Integer, db.ForeignKey("batches.id"), nullable=False, index=True)
    full_name = db.Column(db.String(140), nullable=False)
    udise_no = db.Column(db.String(40), nullable=True)
    pen_no = db.Column(db.String(40), nullable=True)
    student_aadhaar = db.Column(db.String(20), nullable=True)
    father_name = db.Column(db.String(140), nullable=False)
    father_occupation = db.Column(db.String(100), nullable=True)
    father_aadhaar = db.Column(db.String(20), nullable=True)
    mother_name = db.Column(db.String(140), nullable=False)
    mother_aadhaar = db.Column(db.String(20), nullable=True)
    phone = db.Column(db.String(30), nullable=False)
    email = db.Column(db.String(160), nullable=False)
    address = db.Column(db.Text, nullable=True)
    discount_amount = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    net_fee = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    is_promoted = db.Column(db.Boolean, nullable=False, default=False)
    promoted_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class FeeMaster(db.Model):
    __tablename__ = "fee_masters"

    id = db.Column(db.Integer, primary_key=True)
    academic_year = db.Column(db.String(20), nullable=False, index=True)
    class_id = db.Column(db.Integer, db.ForeignKey("school_classes.id"), nullable=False, index=True)
    admission_fee = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    monthly_fee = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    exam_fee = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    other_fee = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    __table_args__ = (db.UniqueConstraint("academic_year", "class_id", name="uq_fee_master_year_class"),)


class TransportMaster(db.Model):
    __tablename__ = "transport_masters"

    id = db.Column(db.Integer, primary_key=True)
    academic_year = db.Column(db.String(20), nullable=False, index=True)
    destination = db.Column(db.String(120), nullable=False)
    monthly_fee = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    is_active = db.Column(db.Boolean, nullable=False, default=True)


class StudentTransport(db.Model):
    __tablename__ = "student_transports"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), unique=True, nullable=False)
    transport_id = db.Column(db.Integer, db.ForeignKey("transport_masters.id"), nullable=False)
    selected_months = db.Column(db.Text, nullable=False, default="")
    monthly_rate = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    total_transport_fee = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)


class FeeTransaction(db.Model):
    __tablename__ = "fee_transactions"

    id = db.Column(db.Integer, primary_key=True)
    receipt_no = db.Column(db.String(40), unique=True, nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    fee_month = db.Column(db.String(40), nullable=False, default="General")
    admission_paid = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    monthly_paid = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    exam_paid = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    other_paid = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    transport_paid = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    discount_given = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    amount_paid = db.Column(db.Numeric(12, 2), nullable=False, default=0.00)
    payment_mode = db.Column(db.String(40), nullable=False, default="Cash")
    collected_by = db.Column(db.String(120), nullable=False, default="Admin")
    paid_date = db.Column(db.Date, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class Attendance(db.Model):
    __tablename__ = "attendance"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    date = db.Column(db.Date, nullable=False, index=True)
    status = db.Column(db.String(20), nullable=False, default="Present")
    marked_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    __table_args__ = (db.UniqueConstraint("student_id", "date", name="uq_student_attendance_date"),)


class TestMark(db.Model):
    __tablename__ = "test_marks"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subjects.id", ondelete="CASCADE"), nullable=False, index=True)
    exam_name = db.Column(db.String(80), nullable=False)
    marks_obtained = db.Column(db.Numeric(8, 2), nullable=False, default=0.00)
    max_marks = db.Column(db.Numeric(8, 2), nullable=False, default=20.00)
    recorded_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    __table_args__ = (
        db.UniqueConstraint("student_id", "subject_id", "exam_name", name="uq_student_subject_exam"),
    )


class StudentResult(db.Model):
    __tablename__ = "student_results"

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id", ondelete="CASCADE"), unique=True, nullable=False)
    character_remark = db.Column(db.String(80), nullable=True, default="Good")
    discipline_remark = db.Column(db.String(80), nullable=True, default="Good")
    promoted_to = db.Column(db.String(80), nullable=True)
    rank_term1 = db.Column(db.String(40), nullable=True)
    rank_term2 = db.Column(db.String(40), nullable=True)
    overall_rank = db.Column(db.String(40), nullable=True)
    remark_term1 = db.Column(db.String(120), nullable=True, default="Good")
    remark_term2 = db.Column(db.String(120), nullable=True, default="Good")
    checked_by = db.Column(db.String(120), nullable=True)


class Notice(db.Model):
    __tablename__ = "notices"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    target_audience = db.Column(db.String(80), nullable=False, default="All Staff & Students")
    posted_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class SchoolProfile(db.Model):
    __tablename__ = "school_profiles"

    id = db.Column(db.Integer, primary_key=True)
    school_name = db.Column(db.String(200), nullable=False, default="EduFlow CRM")
    tagline = db.Column(db.String(255), nullable=True)
    address = db.Column(db.Text, nullable=True)
    logo_url = db.Column(db.String(255), nullable=True)
