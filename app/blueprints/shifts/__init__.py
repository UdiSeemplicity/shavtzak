from flask import Blueprint

shifts_bp = Blueprint('shifts', __name__, template_folder='../../templates/shifts')

from app.blueprints.shifts import routes  # noqa: E402, F401
