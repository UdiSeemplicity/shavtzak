from flask import render_template, request, abort
from flask_login import login_required, current_user
from app.blueprints.audit import audit_bp
from app.models.audit_log import AuditLog

PER_PAGE = 50


@audit_bp.before_request
@login_required
def require_admin():
    if not current_user.is_admin:
        abort(403)


@audit_bp.route('/')
def list_audit():
    """Show paginated audit log entries, newest first."""
    page = request.args.get('page', 1, type=int)
    pagination = AuditLog.query.order_by(AuditLog.created_at.desc()).paginate(
        page=page, per_page=PER_PAGE, error_out=False,
    )
    return render_template('audit/list.html', pagination=pagination, entries=pagination.items)
