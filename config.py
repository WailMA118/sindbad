import os
from dotenv import load_dotenv

load_dotenv()


def _require(key: str) -> str:
    """Raise at startup if a required env variable is missing."""
    value = os.getenv(key)
    if not value:
        raise EnvironmentError(
            f"Missing required environment variable: '{key}'. "
            f"Check your .env file."
        )
    return value


class Config:
    # ─── Core ────────────────────────────────────────────────────────────────
    SECRET_KEY = _require('SECRET_KEY')
    DEBUG      = False
    TESTING    = False

    # ─── MySQL ────────────────────────────────────────────────────────────────
    MYSQL_HOST        = os.getenv('MYSQL_HOST', 'localhost')
    MYSQL_USER        = os.getenv('MYSQL_USER', 'root')
    MYSQL_PASSWORD    = _require('MYSQL_PASSWORD')
    MYSQL_DB          = os.getenv('MYSQL_DB', 'tourism_system_v3')
    MYSQL_CURSORCLASS = 'DictCursor'

    # ─── Session Security ─────────────────────────────────────────────────────
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE   = False  # overridden in ProductionConfig

    # ─── Mail ─────────────────────────────────────────────────────────────────
    MAIL_SERVER         = os.getenv('MAIL_SERVER', 'smtp.gmail.com')
    MAIL_PORT           = int(os.getenv('MAIL_PORT', 587))
    MAIL_USE_TLS        = True
    MAIL_USE_SSL        = False
    MAIL_USERNAME       = _require('MAIL_USERNAME')
    MAIL_PASSWORD       = _require('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = ('Palestine Tourism', os.getenv('MAIL_USERNAME', ''))
    FRONTEND_URL = os.getenv('FRONTEND_URL', 'http://localhost:5000')

    # ─── Auth Tokens ─────────────────────────────────────────────────────────
    VERIFY_TOKEN_EXPIRY_HOURS = int(os.getenv('VERIFY_TOKEN_EXPIRY_HOURS', 24))
    RESET_TOKEN_EXPIRY_HOURS  = int(os.getenv('RESET_TOKEN_EXPIRY_HOURS', 1))

    # ─── CORS ────────────────────────────────────────────────────────────────
    CORS_ORIGINS = os.getenv('CORS_ORIGINS', 'http://localhost:3000').split(',')


class DevelopmentConfig(Config):
    DEBUG = True
    SESSION_COOKIE_SECURE = False


class ProductionConfig(Config):
    DEBUG = False
    SESSION_COOKIE_SECURE = True
    SESSION_COOKIE_SAMESITE = 'Strict'


class TestingConfig(Config):
    TESTING = True
    DEBUG   = True
    MYSQL_DB = os.getenv('MYSQL_TEST_DB', 'tourism_system_v2_test')


# ─── Config selector ─────────────────────────────────────────────────────────
config_map = {
    'development': DevelopmentConfig,
    'production':  ProductionConfig,
    'testing':     TestingConfig,
}

def get_config():
    env = os.getenv('FLASK_ENV', 'development')
    cfg = config_map.get(env)
    if cfg is None:
        raise EnvironmentError(
            f"Unknown FLASK_ENV value: '{env}'. "
            f"Choose from: {list(config_map.keys())}"
        )
    return cfg