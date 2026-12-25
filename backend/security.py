import bleach
from flask import jsonify, request
from flask_limiter import Limiter
from flask_limiter.errors import RateLimitExceeded
from flask_limiter.util import get_remote_address

limiter = Limiter(
    key_func=get_remote_address,
    default_limits=["300 per hour"],
    headers_enabled=True,
)


def sanitize_plain_text(value):
    if value is None:
        return ""
    cleaned = bleach.clean(str(value), tags=[], attributes={}, strip=True)
    return cleaned.strip()


def validate_production_secrets(app):
    if app.config.get("IS_PRODUCTION"):
        secret = app.config.get("SECRET_KEY") or ""
        jwt_secret = app.config.get("JWT_SECRET_KEY") or ""
        if len(secret) < 32 or len(jwt_secret) < 32:
            raise RuntimeError(
                "Production startup blocked: set SECRET_KEY and JWT_SECRET_KEY (>= 32 chars) in backend/.env."
            )


def init_security_headers(app):
    @app.after_request
    def apply_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
            "style-src 'self' 'unsafe-inline' https://cdnjs.cloudflare.com; "
            "img-src 'self' data: blob:; "
            "font-src 'self' https://cdnjs.cloudflare.com; "
            "connect-src 'self'; "
            "frame-ancestors 'none';",
        )
        if app.config.get("IS_PRODUCTION") and (
            request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"
        ):
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.errorhandler(RateLimitExceeded)
    @app.errorhandler(429)
    def handle_rate_limit(_err):
        return jsonify({"error": "Too many requests. Please try again later."}), 429
