from functools import wraps
from flask import jsonify
from flask_login import current_user


def admin_required(fn):
    """
    Enforces admin-only access on a route.
    Must be placed AFTER @login_required so unauthenticated
    users get 401 before reaching this check.

    Usage:
        @app.route('/admin/something')
        @login_required
        @admin_required
        def something():
            ...
    """
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user.is_admin:
            return jsonify({
                'success': False,
                'message': 'Admin access required.'
            }), 403
        return fn(*args, **kwargs)
    return wrapper