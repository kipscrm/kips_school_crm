from flask import Blueprint, request, jsonify
from flask_jwt_extended import create_access_token
from models import db, User
from security import limiter

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/login", methods=["POST"])
@limiter.limit("5 per minute")
def login():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    password = data.get("password") or ""

    if not email or not password:
        return jsonify({"error": "Wrong ID / Password"}), 400

    user = User.query.filter(db.func.lower(User.email) == email).first()
    if not user or not user.check_password(password):
        return jsonify({"error": "Wrong ID / Password"}), 401

    if user.is_active is False:
        return jsonify({"error": "Account is deactivated. Contact Admin."}), 403

    access_token = create_access_token(
        identity=str(user.id),
        additional_claims={"role": user.role, "name": user.name},
    )

    return jsonify({
        "access_token": access_token,
        "role": user.role,
        "name": user.name,
    }), 200
