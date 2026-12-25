import os
from flask import Flask, jsonify, send_from_directory
from flask_cors import CORS
from flask_jwt_extended import JWTManager
from flask_migrate import Migrate
from werkzeug.middleware.proxy_fix import ProxyFix
from config import Config
import models
from models import db
from security import init_security_headers, limiter, validate_production_secrets
from routes.auth_routes import auth_bp
from routes.academic_routes import academic_bp
from routes.operations_routes import operations_bp
from routes.fee_routes import fee_bp

FRONTEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "frontend"))
MIGRATIONS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "migrations"))

migrate = Migrate()
jwt = JWTManager()


def create_app():
    app = Flask(__name__, static_folder=FRONTEND_DIR, static_url_path="")
    app.config.from_object(Config)
    validate_production_secrets(app)

    if app.config.get("IS_PRODUCTION"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    CORS(
        app,
        resources={r"/api/*": {"origins": app.config["CORS_ORIGINS"]}},
        supports_credentials=bool(app.config.get("JWT_COOKIE_CSRF_PROTECT")),
    )

    app.config.setdefault("RATELIMIT_ENABLED", True)
    app.config.setdefault("RATELIMIT_STORAGE_URI", "memory://")

    db.init_app(app)
    migrate.init_app(app, db, directory=MIGRATIONS_DIR)
    jwt.init_app(app)
    limiter.init_app(app)
    init_security_headers(app)

    app.register_blueprint(auth_bp, url_prefix="/api/auth")
    app.register_blueprint(academic_bp, url_prefix="/api/academic")
    app.register_blueprint(operations_bp, url_prefix="/api/operations")
    app.register_blueprint(fee_bp, url_prefix="/api/fees")

    @app.route("/")
    def serve_login():
        return send_from_directory(FRONTEND_DIR, "index.html")

    @app.route("/<path:filename>")
    def serve_frontend(filename):
        safe_path = os.path.abspath(os.path.join(FRONTEND_DIR, filename))
        if not safe_path.startswith(FRONTEND_DIR + os.sep) or not os.path.isfile(safe_path):
            return jsonify({"error": "Not found"}), 404
        return send_from_directory(FRONTEND_DIR, filename)

    return app


if __name__ == "__main__":
    app = create_app()
    debug_enabled = os.getenv("FLASK_DEBUG", "0") == "1" and not app.config.get("IS_PRODUCTION")
    app.run(debug=debug_enabled, port=5000)
