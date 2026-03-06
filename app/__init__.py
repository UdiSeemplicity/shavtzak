import click
from flask import Flask, redirect, url_for, render_template
from flask_login import login_required
from app.config import config
from app.extensions import db, migrate, login_manager


def create_app(config_name='development'):
    app = Flask(__name__)
    app.config.from_object(config[config_name])

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)

    from app.models import soldier, post, shift, assignment, user  # noqa: F401

    from app.models.user import User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    from app.blueprints.auth import auth_bp
    from app.blueprints.soldiers import soldiers_bp
    from app.blueprints.posts import posts_bp
    from app.blueprints.shifts import shifts_bp
    from app.blueprints.schedule import schedule_bp
    from app.blueprints.api import api_bp
    from app.blueprints.analytics import analytics_bp
    from app.blueprints.snapshots import snapshots_bp
    from app.blueprints.validations import validations_bp

    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(soldiers_bp, url_prefix='/soldiers')
    app.register_blueprint(posts_bp, url_prefix='/posts')
    app.register_blueprint(shifts_bp, url_prefix='/shifts')
    app.register_blueprint(schedule_bp, url_prefix='/schedule')
    app.register_blueprint(api_bp, url_prefix='/api')
    app.register_blueprint(analytics_bp, url_prefix='/analytics')
    app.register_blueprint(snapshots_bp, url_prefix='/snapshots')
    app.register_blueprint(validations_bp, url_prefix='/validations')

    @app.route('/')
    @login_required
    def index():
        return redirect(url_for('schedule.weekly_view'))

    @app.errorhandler(403)
    def forbidden(e):
        return render_template('errors/403.html'), 403

    # CLI commands for user management
    @app.cli.command('create-admin')
    @click.argument('username')
    @click.option('--password', prompt=True, hide_input=True, confirmation_prompt=True)
    @click.option('--display-name', default='מנהל')
    def create_admin(username, password, display_name):
        """Create an admin user."""
        if User.query.filter_by(username=username).first():
            click.echo(f'Error: User "{username}" already exists.')
            return
        u = User(username=username, role='admin', display_name=display_name)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        click.echo(f'Admin user "{username}" created.')

    @app.cli.command('create-viewer')
    @click.argument('username')
    @click.option('--password', prompt=True, hide_input=True, confirmation_prompt=True)
    @click.option('--display-name', default='צופה')
    def create_viewer(username, password, display_name):
        """Create a viewer user."""
        if User.query.filter_by(username=username).first():
            click.echo(f'Error: User "{username}" already exists.')
            return
        u = User(username=username, role='viewer', display_name=display_name)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        click.echo(f'Viewer user "{username}" created.')

    # Data export/import commands
    from data_sync import register_commands
    register_commands(app)

    return app
