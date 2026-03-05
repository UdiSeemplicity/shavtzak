from flask import Blueprint

schedule_bp = Blueprint('schedule', __name__, template_folder='../../templates/schedule')

from app.blueprints.schedule import routes  # noqa: E402, F401
