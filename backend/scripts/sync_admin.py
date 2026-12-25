import os
import sys
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, BASE_DIR)
load_dotenv(os.path.join(BASE_DIR, ".env"), override=False)

from app import create_app
from models import db, User

email = (os.getenv("BOOTSTRAP_ADMIN_EMAIL") or "").strip().lower()
password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD") or ""

if not email or not password:
    raise SystemExit("Set BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD in backend/.env first.")
if len(password) < 8:
    raise SystemExit("BOOTSTRAP_ADMIN_PASSWORD must be at least 8 characters.")

app = create_app()
with app.app_context():
    user = User.query.filter(db.func.lower(User.email) == email).first()
    if not user:
        user = User(
            name="Admin",
            email=email,
            phone="0000000000",
            role="admin",
            is_active=True,
        )
        db.session.add(user)
    else:
        user.role = "admin"
        user.is_active = True

    user.set_password(password)
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    print(f"Synced admin account: {user.email}")
