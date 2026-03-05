from flask import Blueprint

soldiers_bp = Blueprint('soldiers', __name__, template_folder='../../templates/soldiers')

from app.blueprints.soldiers import routes  # noqa: E402, F401
