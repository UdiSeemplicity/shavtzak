from flask import Blueprint

audit_bp = Blueprint('audit', __name__, template_folder='../../templates/audit')

from app.blueprints.audit import routes  # noqa: E402, F401
