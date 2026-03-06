from flask import Blueprint

snapshots_bp = Blueprint('snapshots', __name__, template_folder='../../templates/snapshots')
from app.blueprints.snapshots import routes  # noqa: E402, F401
