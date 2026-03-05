from functools import wraps
from flask import abort
from flask_login import current_user


def admin_required(f):
    """Decorator that requires the current user to be an admin.
    Place AFTER @login_required or blueprint before_request login check."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_admin:
            abort(403)
        return f(*args, **kwargs)
    return decorated_function
