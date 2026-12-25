import os
from datetime import timedelta
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"), override=False)


def _csv_env(name, default):
    raw = os.getenv(name, "")
    items = [item.strip() for item in raw.split(",") if item.strip()]
    return items or default


class Config:
    ENV_NAME = os.getenv("FLASK_ENV", os.getenv("APP_ENV", "development")).strip().lower()
    IS_PRODUCTION = ENV_NAME in ("production", "prod")

    # Database
    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL") or (
        None if IS_PRODUCTION else "postgresql://postgres:postgres@127.0.0.1:5432/school_crm"
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}

    # Flask & JWT secrets (static values from backend/.env; never random per startup)
    SECRET_KEY = os.getenv("SECRET_KEY") or (None if IS_PRODUCTION else "dev-secret-change-me")
    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY") or (None if IS_PRODUCTION else "super-secret-school-crm-key")
    JWT_ACCESS_TOKEN_EXPIRES = timedelta(hours=int(os.getenv("JWT_EXPIRES_HOURS", "12")))
    JWT_TOKEN_LOCATION = ["headers"]

    # Optional cookie+CSRF mode
    JWT_COOKIE_SECURE = IS_PRODUCTION
    JWT_COOKIE_SAMESITE = "Lax"
    JWT_COOKIE_CSRF_PROTECT = os.getenv("JWT_COOKIE_CSRF_PROTECT", "false").lower() == "true"

    # Uploads, CORS & rate limiting
    MAX_CONTENT_LENGTH = int(os.getenv("MAX_UPLOAD_BYTES", str(2 * 1024 * 1024)))
    CORS_ORIGINS = _csv_env(
        "CORS_ORIGINS",
        ["http://127.0.0.1:5000", "http://localhost:5000"],
    )
    RATELIMIT_STORAGE_URI = os.getenv("RATELIMIT_STORAGE_URI", "memory://")
