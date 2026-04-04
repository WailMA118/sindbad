import logging
from flask import Flask, jsonify
from flask_cors import CORS
from flask_login import LoginManager

from config import get_config
from models.db import mysql
from utils.email import mail
from models.user_model import register_user_loader


def create_app():
    app = Flask(__name__)

    # ─── Load Environment-Aware Config ───────────────────────────────────────
    app.config.from_object(get_config())

    # ─── Logging ─────────────────────────────────────────────────────────────
    _configure_logging(app)

    # ─── Initialize Extensions ───────────────────────────────────────────────
    mysql.init_app(app)
    mail.init_app(app)

    CORS(app, origins=app.config['CORS_ORIGINS'], supports_credentials=True)

    # ─── Flask-Login ─────────────────────────────────────────────────────────
    login_manager = LoginManager()
    login_manager.init_app(app)

    @login_manager.unauthorized_handler
    def unauthorized():
        """
        Return 401 JSON instead of redirecting to a login page.
        This API is consumed by a separate frontend — HTML redirects
        are not appropriate for unauthenticated API requests.
        """
        return jsonify({
            'success': False,
            'message': 'Authentication required.'
        }), 401

    register_user_loader(login_manager)

    # ─── Register Blueprints ──────────────────────────────────────────────────
    from routes.auth    import auth_bp
    from routes.user    import user_bp
    from routes.booking import booking_bp
    from routes.admin   import admin_bp
    from routes.pages   import pages_bp

    app.register_blueprint(auth_bp,    url_prefix='/auth')
    app.register_blueprint(user_bp,    url_prefix='/user')
    app.register_blueprint(booking_bp, url_prefix='/booking')
    app.register_blueprint(admin_bp,   url_prefix='/admin')
    app.register_blueprint(pages_bp)

    # ─── Error Handlers ───────────────────────────────────────────────────────
    _register_error_handlers(app)

    return app


# ─── Logging Setup ────────────────────────────────────────────────────────────
def _configure_logging(app: Flask):
    level = logging.DEBUG if app.config.get('DEBUG') else logging.INFO
    logging.basicConfig(
        level  = level,
        format = '[%(asctime)s] %(levelname)s in %(module)s: %(message)s',
    )
    app.logger.setLevel(level)


# ─── Error Handlers ───────────────────────────────────────────────────────────
def _register_error_handlers(app: Flask):
    from flask import render_template

    @app.errorhandler(403)
    def forbidden(e):
        return jsonify({'success': False, 'message': 'Forbidden.'}), 403

    @app.errorhandler(404)
    def not_found(e):
        return jsonify({'success': False, 'message': 'Resource not found.'}), 404

    @app.errorhandler(500)
    def server_error(e):
        app.logger.error("Internal server error: %s", e)
        return jsonify({'success': False, 'message': 'Internal server error.'}), 500


# ─── Entry Point ──────────────────────────────────────────────────────────────
if __name__ == '__main__':
    app = create_app()
    app.run()