import hmac
import logging
import re
import secrets

import bcrypt
from datetime import datetime, timedelta, timezone
from flask import Blueprint, request, jsonify, current_app
from flask_login import login_user, logout_user, login_required

from models.db import get_cursor, close_cursor, commit, rollback
from models.user_model import User
from utils.email import send_verification_email, send_password_reset_email

auth_bp = Blueprint('auth', __name__)
logger  = logging.getLogger(__name__)

# Basic email regex — good enough for an MVP
_EMAIL_RE = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')


# ─── Shared Validators ────────────────────────────────────────────────────────
def _is_valid_email(email: str) -> bool:
    return bool(_EMAIL_RE.match(email))


def _is_valid_password(password: str) -> bool:
    """Minimum 8 characters. No strip — whitespace is valid in passwords."""
    return isinstance(password, str) and len(password) >= 8


def _require_json(*fields, data: dict) -> tuple[dict | None, str | None]:
    """
    Extracts and validates required string fields from a JSON body.
    Returns (values_dict, error_message).
    Password fields are intentionally NOT stripped.
    """
    result = {}
    for field in fields:
        value = data.get(field)
        if field == 'password' or field == 'new_password':
            # Never strip passwords
            if not isinstance(value, str) or not value:
                return None, f"'{field}' is required."
            result[field] = value
        else:
            if not isinstance(value, str) or not value.strip():
                return None, f"'{field}' is required."
            result[field] = value.strip().lower() if 'email' in field else value.strip()
    return result, None


# ─── Token Helpers ────────────────────────────────────────────────────────────
def _generate_token() -> tuple[str, str]:
    """
    Generates a secure random token.
    Returns (raw_token, hashed_token).
    raw_token is sent to the user; hashed_token is stored in the DB.
    """
    raw     = secrets.token_urlsafe(32)
    hashed  = bcrypt.hashpw(raw.encode(), bcrypt.gensalt()).decode()
    return raw, hashed


def _verify_token(raw: str, hashed: str) -> bool:
    """Constant-time comparison of a raw token against its stored hash."""
    return bcrypt.checkpw(raw.encode(), hashed.encode())


def _store_token(cur, user_id: int, hashed_token: str, token_type: str,
                 expiry_hours: int):
    """
    Inserts a hashed token into auth_tokens.
    Deletes any existing tokens of the same type for this user first.
    """
    cur.execute(
        "DELETE FROM auth_tokens WHERE user_id = %s AND type = %s",
        (user_id, token_type)
    )
    expires_at = datetime.now(timezone.utc) + timedelta(hours=expiry_hours)
    cur.execute(
        """INSERT INTO auth_tokens (user_id, token, type, expires_at)
           VALUES (%s, %s, %s, %s)""",
        (user_id, hashed_token, token_type, expires_at)
    )


# =============================================================================
# POST /auth/register
# =============================================================================
@auth_bp.route('/register', methods=['POST'])
def register():
    """
    Register a new user account.
    Sends a verification email on success.
    """
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'success': False, 'message': 'Invalid or missing JSON body.'}), 400

    fields, err = _require_json('name', 'email', 'password', data=data)
    if err:
        return jsonify({'success': False, 'message': err}), 400

    name, email, password = fields['name'], fields['email'], fields['password']

    if not _is_valid_email(email):
        return jsonify({'success': False, 'message': 'Invalid email address.'}), 400

    if not _is_valid_password(password):
        return jsonify({'success': False,
                        'message': 'Password must be at least 8 characters.'}), 400

    cur = None
    try:
        cur = get_cursor()

        cur.execute("SELECT user_id FROM users WHERE email = %s", (email,))
        if cur.fetchone():
            return jsonify({'success': False,
                            'message': 'An account with this email already exists.'}), 409

        hashed_pw = bcrypt.hashpw(
            password.encode('utf-8'),
            bcrypt.gensalt()
        ).decode('utf-8')

        cur.execute(
            "INSERT INTO users (name, email, password_hash) VALUES (%s, %s, %s)",
            (name, email, hashed_pw)
        )
        user_id = cur.lastrowid   

        raw_token, hashed_token = _generate_token()
        expiry_hours = current_app.config.get('VERIFY_TOKEN_EXPIRY_HOURS', 24)
        _store_token(cur, user_id, hashed_token, 'verify', expiry_hours)

        commit()

        send_verification_email(email, raw_token)

        return jsonify({
            'success': True,
            'message': 'Registration successful. Please check your email to verify your account.'
        }), 201

    except Exception as e:
        rollback()
        logger.error("[register] %s", e)
        return jsonify({'success': False,
                        'message': 'Registration failed. Please try again.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# POST /auth/login
# =============================================================================
@auth_bp.route('/login', methods=['POST'])
def login():
    """
    Authenticate a user and create a session.
    Unverified accounts are rejected with 403.
    """
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'success': False, 'message': 'Invalid or missing JSON body.'}), 400

    fields, err = _require_json('email', 'password', data=data)
    if err:
        return jsonify({'success': False, 'message': err}), 400

    email, password = fields['email'], fields['password']

    try:
        user = User.get_by_email(email)   # uses _AUTH_COLUMNS — includes password_hash

        if not user:
            return jsonify({'success': False,
                            'message': 'Invalid email or password.'}), 401

        if not user.is_verified:
            return jsonify({'success': False,
                            'message': 'Please verify your email before logging in.'}), 403

        if not bcrypt.checkpw(password.encode('utf-8'),
                               user.password_hash.encode('utf-8')):
            return jsonify({'success': False,
                            'message': 'Invalid email or password.'}), 401

        login_user(user)

        return jsonify({
            'success': True,
            'message': 'Login successful.',
            'user': {
                'user_id' : user.user_id,
                'name'    : user.name,
                'email'   : user.email,
                'is_admin': user.is_admin,
            }
        }), 200

    except Exception as e:
        logger.error("[login] %s", e)
        return jsonify({'success': False,
                        'message': 'Login failed. Please try again.'}), 500


# =============================================================================
# POST /auth/logout
# =============================================================================
@auth_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    """Destroy the current user session."""
    logout_user()
    return jsonify({'success': True, 'message': 'Logged out successfully.'}), 200


# =============================================================================
# GET /auth/verify_email/<token>
# =============================================================================
@auth_bp.route('/verify_email/<token>', methods=['GET'])
def verify_email(token):
    """
    Verify a user's email using the token sent during registration.
    Token is looked up by user_id embedded in the URL — but here we
    receive only the raw token, so we must search auth_tokens.
    """
    cur = None
    try:
        cur = get_cursor()

        # Fetch all unexpired verify tokens — then do constant-time comparison
        cur.execute("""
            SELECT at.token, at.user_id, at.expires_at,
                   u.is_verified
            FROM auth_tokens at
            JOIN users u ON u.user_id = at.user_id
            WHERE at.type = 'verify'
              AND at.expires_at > %s
        """, (datetime.now(timezone.utc),))
        rows = cur.fetchall()

        matched = None
        for row in rows:
            if _verify_token(token, row['token']):
                matched = row
                break

        if not matched:
            return jsonify({'success': False,
                            'message': 'Invalid or expired verification link.'}), 400

        if matched['is_verified']:
            return jsonify({'success': True,
                            'message': 'Email already verified. You can log in.'}), 200

        cur.execute(
            "UPDATE users SET is_verified = TRUE WHERE user_id = %s",
            (matched['user_id'],)
        )
        cur.execute(
            "DELETE FROM auth_tokens WHERE user_id = %s AND type = 'verify'",
            (matched['user_id'],)
        )
        commit()

        return jsonify({'success': True,
                        'message': 'Email verified successfully. You can now log in.'}), 200

    except Exception as e:
        rollback()
        logger.error("[verify_email] %s", e)
        return jsonify({'success': False,
                        'message': 'Verification failed. Please try again.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# POST /auth/forgot_password
# =============================================================================
@auth_bp.route('/forgot_password', methods=['POST'])
def forgot_password():
    """
    Request a password reset.
    Always returns 200 to avoid leaking whether an email is registered.
    """
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'success': False, 'message': 'Invalid or missing JSON body.'}), 400

    fields, err = _require_json('email', data=data)
    if err:
        return jsonify({'success': False, 'message': err}), 400

    email = fields['email']
    _SAFE_RESPONSE = jsonify({
        'success': True,
        'message': 'If this email is registered, a reset link will be sent.'
    }), 200

    cur = None
    try:
        cur = get_cursor()
        cur.execute("SELECT user_id FROM users WHERE email = %s", (email,))
        user_row = cur.fetchone()

        if not user_row:
            return _SAFE_RESPONSE  # don't reveal existence

        raw_token, hashed_token = _generate_token()
        expiry_hours = current_app.config.get('RESET_TOKEN_EXPIRY_HOURS', 1)
        _store_token(cur, user_row['user_id'], hashed_token, 'reset', expiry_hours)
        commit()

        send_password_reset_email(email, raw_token)

        return _SAFE_RESPONSE

    except Exception as e:
        rollback()
        logger.error("[forgot_password] %s", e)
        return jsonify({'success': False,
                        'message': 'Request failed. Please try again.'}), 500
    finally:
        close_cursor(cur)


# =============================================================================
# POST /auth/reset_password
# =============================================================================
@auth_bp.route('/reset_password', methods=['POST'])
def reset_password():
    """
    Reset a user's password using a valid reset token.
    Token is consumed (deleted) after successful use.
    """
    data = request.get_json(silent=True)
    if not data:
        return jsonify({'success': False, 'message': 'Invalid or missing JSON body.'}), 400

    fields, err = _require_json('email', 'token', 'password', data=data)
    if err:
        return jsonify({'success': False, 'message': err}), 400

    email, raw_token, new_password = (
        fields['email'], fields['token'], fields['password']
    )

    if not _is_valid_password(new_password):
        return jsonify({'success': False,
                        'message': 'Password must be at least 8 characters.'}), 400

    cur = None
    try:
        cur = get_cursor()

        cur.execute("""
            SELECT at.token, at.user_id, at.expires_at
            FROM auth_tokens at
            JOIN users u ON u.user_id = at.user_id
            WHERE u.email  = %s
              AND at.type  = 'reset'
            ORDER BY at.expires_at DESC
            LIMIT 1
        """, (email,))
        token_row = cur.fetchone()

        if not token_row:
            return jsonify({'success': False,
                            'message': 'No reset token found for this account.'}), 400

        # Expiry check
        expires_at = token_row['expires_at']
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if datetime.now(timezone.utc) > expires_at:
            return jsonify({'success': False,
                            'message': 'Reset token has expired. Please request a new one.'}), 400

        # Constant-time token comparison
        if not _verify_token(raw_token, token_row['token']):
            return jsonify({'success': False, 'message': 'Invalid reset token.'}), 400

        hashed_pw = bcrypt.hashpw(
            new_password.encode('utf-8'),
            bcrypt.gensalt()
        ).decode('utf-8')

        cur.execute(
            "UPDATE users SET password_hash = %s WHERE user_id = %s",
            (hashed_pw, token_row['user_id'])
        )
        cur.execute(
            "DELETE FROM auth_tokens WHERE user_id = %s AND type = 'reset'",
            (token_row['user_id'],)
        )
        commit()

        return jsonify({'success': True,
                        'message': 'Password reset successfully.'}), 200

    except Exception as e:
        rollback()
        logger.error("[reset_password] %s", e)
        return jsonify({'success': False,
                        'message': 'Password reset failed. Please try again.'}), 500
    finally:
        close_cursor(cur)