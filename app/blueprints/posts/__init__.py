from flask import Blueprint

posts_bp = Blueprint('posts', __name__, template_folder='../../templates/posts')

from app.blueprints.posts import routes  # noqa: E402, F401
