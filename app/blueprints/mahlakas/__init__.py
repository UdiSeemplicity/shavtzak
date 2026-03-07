from flask import Blueprint

mahlakas_bp = Blueprint('mahlakas', __name__, template_folder='../../templates/mahlakas')

from app.blueprints.mahlakas import routes  # noqa: E402, F401
