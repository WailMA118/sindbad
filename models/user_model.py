import logging
from flask_login import UserMixin
from models.db import get_cursor, close_cursor

logger = logging.getLogger(__name__)

# Columns fetched on every request (excludes password_hash)
_BASE_COLUMNS = "user_id, name, email, is_verified, is_admin, created_at"

# Columns fetched only during login (includes password_hash)
_AUTH_COLUMNS = "user_id, name, email, password_hash, is_verified, is_admin, created_at"


class User(UserMixin):
    def __init__(self, user_id, name, email, password_hash,
                 is_verified, is_admin, created_at):
        self.id            = user_id
        self.name          = name
        self.email         = email
        self.password_hash = password_hash
        self.is_verified   = bool(is_verified)
        self.is_admin      = bool(is_admin)
        self.created_at    = created_at

    @property
    def user_id(self):
        """Alias for self.id — keeps route code readable."""
        return self.id

    @property
    def is_active(self):
        """
        Flask-Login uses this to block unverified users from @login_required.
        Unverified users cannot log in even with correct credentials.
        """
        return self.is_verified

    # ─── Private Factory ──────────────────────────────────────────────────────
    @classmethod
    def _from_row(cls, row: dict, include_password: bool = False) -> 'User':
        """
        Constructs a User from a DB row dict.
        password_hash is set to None when not fetched (e.g. from get_by_id).
        """
        return cls(
            user_id       = row['user_id'],
            name          = row['name'],
            email         = row['email'],
            password_hash = row.get('password_hash'),  # None if not selected
            is_verified   = row['is_verified'],
            is_admin      = row['is_admin'],
            created_at    = row['created_at'],
        )

    # ─── Queries ──────────────────────────────────────────────────────────────
    @classmethod
    def get_by_id(cls, user_id: int) -> 'User | None':
        """
        Loads a user by primary key. Called by Flask-Login on every request.
        Does NOT fetch password_hash — not needed after login.

        Returns:
            User | None — None only if the user genuinely doesn't exist.

        Raises:
            RuntimeError: On database errors (so Flask-Login doesn't
                          silently treat DB failures as 'user not found').
        """
        cur = None
        try:
            cur = get_cursor()
            cur.execute(
                f"SELECT {_BASE_COLUMNS} FROM users WHERE user_id = %s",
                (user_id,)
            )
            row = cur.fetchone()
            return cls._from_row(row) if row else None
        except Exception as e:
            logger.error("get_by_id(%s) failed: %s", user_id, e)
            raise RuntimeError("Failed to load user from database.") from e
        finally:
            close_cursor(cur)

    @classmethod
    def get_by_email(cls, email: str) -> 'User | None':
        """
        Loads a user by email — includes password_hash for login verification.
        Only use this in the login/auth flow.

        Returns:
            User | None
        """
        cur = None
        try:
            cur = get_cursor()
            cur.execute(
                f"SELECT {_AUTH_COLUMNS} FROM users WHERE email = %s",
                (email,)
            )
            row = cur.fetchone()
            return cls._from_row(row) if row else None
        except Exception as e:
            logger.error("get_by_email(%s) failed: %s", email, e)
            raise RuntimeError("Failed to load user from database.") from e
        finally:
            close_cursor(cur)

    # ─── Representation ───────────────────────────────────────────────────────
    def __repr__(self):
        return (
            f"<User id={self.id} "
            f"name='{self.name}' "
            f"verified={self.is_verified} "
            f"admin={self.is_admin}>"
        )


# ─── Flask-Login Integration ──────────────────────────────────────────────────
def register_user_loader(login_manager):
    """
    Registers the user_loader with Flask-Login.
    Must be called in app.py after login_manager is initialized.

    If get_by_id raises (DB error), Flask-Login will propagate the
    exception rather than silently treating the user as logged out.
    """
    @login_manager.user_loader
    def load_user(user_id):
        return User.get_by_id(int(user_id))