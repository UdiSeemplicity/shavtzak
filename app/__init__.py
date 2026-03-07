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

    from app.models import soldier, post, shift, assignment, user, mahlaka, mahlaka_config  # noqa: F401

    from app.models.user import User
    from app.models.mahlaka import Mahlaka

    # Initialize multi-tenancy auto-filtering
    from app.tenant import init_tenant_listeners
    init_tenant_listeners(db)

    @login_manager.user_loader
    def load_user(user_id):
        # Must bypass tenant filter — user not authenticated yet during session load
        return db.session.execute(
            db.select(User).filter_by(id=int(user_id)),
            execution_options={"skip_tenant_filter": True}
        ).scalar_one_or_none()

    from app.blueprints.auth import auth_bp
    from app.blueprints.soldiers import soldiers_bp
    from app.blueprints.posts import posts_bp
    from app.blueprints.shifts import shifts_bp
    from app.blueprints.schedule import schedule_bp
    from app.blueprints.api import api_bp
    from app.blueprints.analytics import analytics_bp
    from app.blueprints.snapshots import snapshots_bp
    from app.blueprints.validations import validations_bp
    from app.blueprints.mahlakas import mahlakas_bp

    app.register_blueprint(auth_bp, url_prefix='/auth')
    app.register_blueprint(soldiers_bp, url_prefix='/soldiers')
    app.register_blueprint(posts_bp, url_prefix='/posts')
    app.register_blueprint(shifts_bp, url_prefix='/shifts')
    app.register_blueprint(schedule_bp, url_prefix='/schedule')
    app.register_blueprint(api_bp, url_prefix='/api')
    app.register_blueprint(analytics_bp, url_prefix='/analytics')
    app.register_blueprint(snapshots_bp, url_prefix='/snapshots')
    app.register_blueprint(validations_bp, url_prefix='/validations')
    app.register_blueprint(mahlakas_bp, url_prefix='/mahlakas')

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
    @click.option('--mahlaka', prompt='Mahlaka name', help='Name of the mahlaka this user belongs to')
    def create_admin(username, password, display_name, mahlaka):
        """Create an admin user."""
        mah = Mahlaka.query.filter_by(name=mahlaka).first()
        if not mah:
            click.echo(f'Error: Mahlaka "{mahlaka}" does not exist. Create it first with create-mahlaka.')
            return
        if db.session.execute(
            db.select(User).filter_by(username=username, mahlaka_id=mah.id),
            execution_options={"skip_tenant_filter": True}
        ).scalar_one_or_none():
            click.echo(f'Error: User "{username}" already exists in mahlaka "{mahlaka}".')
            return
        u = User(username=username, role='admin', display_name=display_name, mahlaka_id=mah.id)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        click.echo(f'Admin user "{username}" created for mahlaka "{mahlaka}".')

    @app.cli.command('create-viewer')
    @click.argument('username')
    @click.option('--password', prompt=True, hide_input=True, confirmation_prompt=True)
    @click.option('--display-name', default='צופה')
    @click.option('--mahlaka', prompt='Mahlaka name', help='Name of the mahlaka this user belongs to')
    def create_viewer(username, password, display_name, mahlaka):
        """Create a viewer user."""
        mah = Mahlaka.query.filter_by(name=mahlaka).first()
        if not mah:
            click.echo(f'Error: Mahlaka "{mahlaka}" does not exist. Create it first with create-mahlaka.')
            return
        if db.session.execute(
            db.select(User).filter_by(username=username, mahlaka_id=mah.id),
            execution_options={"skip_tenant_filter": True}
        ).scalar_one_or_none():
            click.echo(f'Error: User "{username}" already exists in mahlaka "{mahlaka}".')
            return
        u = User(username=username, role='viewer', display_name=display_name, mahlaka_id=mah.id)
        u.set_password(password)
        db.session.add(u)
        db.session.commit()
        click.echo(f'Viewer user "{username}" created for mahlaka "{mahlaka}".')

    @app.cli.command('create-mahlaka')
    @click.argument('name')
    def create_mahlaka(name):
        """Create a new mahlaka (department)."""
        if Mahlaka.query.filter_by(name=name).first():
            click.echo(f'Error: Mahlaka "{name}" already exists.')
            return
        mah = Mahlaka(name=name)
        db.session.add(mah)
        db.session.flush()
        # Auto-create scheduling config with defaults
        from app.models.mahlaka_config import MahlakaConfig
        cfg = MahlakaConfig(mahlaka_id=mah.id)
        db.session.add(cfg)
        db.session.commit()
        click.echo(f'Mahlaka "{name}" created (id={mah.id}) with default scheduling config.')

    @app.cli.command('list-mahlakas')
    def list_mahlakas():
        """List all mahlakas."""
        mahlakas = Mahlaka.query.all()
        if not mahlakas:
            click.echo('No mahlakas found.')
            return
        for m in mahlakas:
            status = 'active' if m.is_active else 'inactive'
            click.echo(f'  [{m.id}] {m.name} ({status})')

    # Data export/import commands
    from data_sync import register_commands
    register_commands(app)

    return app
