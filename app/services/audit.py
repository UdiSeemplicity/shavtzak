from flask_login import current_user
from app.extensions import db
from app.models.audit_log import AuditLog


def log_action(action, entity_type=None, entity_id=None, details=''):
    """Log an admin action for the audit trail.

    Call this inside a route after the operation succeeds.
    The record is added to the session and committed with the same transaction.

    Args:
        action: Short action key, e.g. 'soldier.create', 'schedule.generate'
        entity_type: Entity type string, e.g. 'soldier', 'shift'
        entity_id: ID of the affected record (optional)
        details: Human-readable description (Hebrew)
    """
    entry = AuditLog(
        user_id=current_user.id,
        mahlaka_id=current_user.mahlaka_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details,
    )
    db.session.add(entry)
