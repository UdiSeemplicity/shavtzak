from flask import Blueprint

validations_bp = Blueprint('validations', __name__, template_folder='../../templates/validations')

from app.blueprints.validations import routes  # noqa: E402, F401
