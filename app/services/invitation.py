"""
Invitation token generation and verification using itsdangerous.

Tokens are HMAC-signed with the app's SECRET_KEY and expire after 48 hours.
No database columns needed — the token encodes the user_id and timestamp.
"""
from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadSignature
from flask import current_app


INVITATION_SALT = 'soldier-invitation'
DEFAULT_EXPIRY_HOURS = 48


def generate_invitation_token(user_id):
    """Generate a time-limited invitation token for a user."""
    s = URLSafeTimedSerializer(current_app.config['SECRET_KEY'])
    return s.dumps({'user_id': user_id}, salt=INVITATION_SALT)


def verify_invitation_token(token, max_age_hours=None):
    """Verify an invitation token. Returns user_id or None."""
    if max_age_hours is None:
        max_age_hours = current_app.config.get('INVITATION_EXPIRY_HOURS', DEFAULT_EXPIRY_HOURS)
    s = URLSafeTimedSerializer(current_app.config['SECRET_KEY'])
    try:
        data = s.loads(token, salt=INVITATION_SALT, max_age=max_age_hours * 3600)
        return data.get('user_id')
    except (SignatureExpired, BadSignature):
        return None
