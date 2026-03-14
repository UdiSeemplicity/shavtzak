"""
Shared fixtures for the Shavtzak test suite.

Uses an in-memory SQLite database so tests run fast without an external DB.
Every test gets a clean database and a fresh Flask app context.
"""

import os
import sqlite3
from datetime import date, datetime, time, timedelta

# Override DB before any app import — TestingConfig reads DATABASE_URL
os.environ['DATABASE_URL'] = 'sqlite://'

# Register adapters so SQLite handles datetime.time in raw SQL parameters
sqlite3.register_adapter(time, lambda t: t.isoformat())
sqlite3.register_converter('time', lambda s: time.fromisoformat(s.decode()))

import pytest

from app import create_app
from app.extensions import db as _db
from app.models.mahlaka import Mahlaka
from app.models.mahlaka_config import MahlakaConfig, DEFAULTS
from app.models.user import User
from app.models.soldier import Soldier, SoldierConstraint, SoldierHomeLeave
from app.models.post import Post, PostRoleRequirement
from app.models.shift import Shift, ShiftTemplate
from app.models.assignment import ShiftAssignment
from app.models.role import Role, seed_default_roles


# ---------------------------------------------------------------------------
# App & DB fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(scope='session')
def app():
    """Create the Flask application with a testing config using SQLite."""
    application = create_app('testing')
    application.config['WTF_CSRF_ENABLED'] = False
    application.config['SERVER_NAME'] = 'localhost'
    return application


@pytest.fixture(autouse=True)
def setup_db(app):
    """Create all tables before each test and drop them after."""
    with app.app_context():
        _db.create_all()
        yield
        _db.session.remove()
        _db.drop_all()


@pytest.fixture
def db(app):
    """Provide the SQLAlchemy db handle inside an app context."""
    with app.app_context():
        yield _db


@pytest.fixture
def set_tenant(app):
    """Provide a context manager to set the tenant override for non-request code."""
    from contextlib import contextmanager
    from flask import g

    @contextmanager
    def _set(mahlaka_id):
        with app.test_request_context():
            g._mahlaka_id_override = mahlaka_id
            yield
    return _set


@pytest.fixture
def client(app):
    """Provide a Flask test client."""
    return app.test_client()


# ---------------------------------------------------------------------------
# Domain-object helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def mahlaka(db):
    """Create a default mahlaka with config and roles."""
    m = Mahlaka(name='test_unit')
    db.session.add(m)
    db.session.flush()

    cfg = MahlakaConfig(mahlaka_id=m.id)
    db.session.add(cfg)

    seed_default_roles(m.id)

    db.session.commit()
    return m


@pytest.fixture
def admin_user(db, mahlaka):
    """Create an admin user in the default mahlaka."""
    u = User(username='admin', role='admin', display_name='Admin',
             mahlaka_id=mahlaka.id)
    u.set_password('password123')
    db.session.add(u)
    db.session.commit()
    return u


@pytest.fixture
def viewer_user(db, mahlaka):
    """Create a viewer user in the default mahlaka."""
    u = User(username='viewer', role='viewer', display_name='Viewer',
             mahlaka_id=mahlaka.id)
    u.set_password('password123')
    db.session.add(u)
    db.session.commit()
    return u


@pytest.fixture
def logged_in_admin(client, admin_user, mahlaka):
    """Log in as admin via the test client."""
    client.post('/auth/login', data={
        'username': 'admin',
        'password': 'password123',
        'mahlaka_id': str(mahlaka.id),
    })
    return admin_user


@pytest.fixture
def logged_in_viewer(client, viewer_user, mahlaka):
    """Log in as viewer via the test client."""
    client.post('/auth/login', data={
        'username': 'viewer',
        'password': 'password123',
        'mahlaka_id': str(mahlaka.id),
    })
    return viewer_user


# ---------------------------------------------------------------------------
# Convenience builders
# ---------------------------------------------------------------------------

def make_soldier(db, mahlaka, first='Test', last='Soldier', role='soldier', **kw):
    """Quickly create an active, available soldier."""
    kw.setdefault('is_active', True)
    kw.setdefault('is_available', True)
    s = Soldier(
        first_name=first, last_name=last, role=role,
        mahlaka_id=mahlaka.id,
        **kw
    )
    db.session.add(s)
    db.session.flush()
    return s


def make_guard_post(db, mahlaka, name='Guard Post', soldiers_required=1, **kw):
    """Create a simple guard post."""
    p = Post(
        name=name, post_type='guard',
        soldiers_required=soldiers_required,
        mahlaka_id=mahlaka.id, is_active=True,
        shift_duration_hours=kw.pop('shift_duration_hours', 4),
        shift_start_time=kw.pop('shift_start_time', time(6, 0)),
        **kw,
    )
    db.session.add(p)
    db.session.flush()
    return p


def make_patrol_post(db, mahlaka, name='Patrol Post',
                     drivers=1, commanders=1, soldiers=2, **kw):
    """Create a patrol post with role requirements."""
    p = Post(
        name=name, post_type='patrol',
        mahlaka_id=mahlaka.id, is_active=True,
        shift_duration_hours=kw.pop('shift_duration_hours', 8),
        shift_start_time=kw.pop('shift_start_time', time(6, 0)),
        **kw,
    )
    db.session.add(p)
    db.session.flush()
    for role, count in [('driver', drivers), ('commander_officer', commanders),
                        ('soldier', soldiers)]:
        if count > 0:
            db.session.add(PostRoleRequirement(post_id=p.id, role=role, count=count))
    db.session.flush()
    return p


def make_shift(db, post, shift_date, start_hour=6, duration=4, **kw):
    """Create a shift for a given post and date."""
    shift_type = kw.pop('shift_type', post.post_type)
    start = datetime.combine(shift_date, time(start_hour, 0))
    end = start + timedelta(hours=duration)
    s = Shift(
        post_id=post.id, shift_type=shift_type,
        start_time=start, end_time=end,
        date=shift_date, **kw
    )
    db.session.add(s)
    db.session.flush()
    return s


def make_assignment(db, shift, soldier, assigned_by='auto'):
    """Create an assignment."""
    a = ShiftAssignment(
        shift_id=shift.id, soldier_id=soldier.id,
        assigned_by=assigned_by,
    )
    db.session.add(a)
    db.session.flush()
    return a


def next_sunday():
    """Return next Sunday from today (or today if Sunday)."""
    today = date.today()
    days_ahead = 6 - today.weekday()  # weekday() 6=Sunday
    if days_ahead <= 0:
        days_ahead += 7
    d = today + timedelta(days=days_ahead)
    # If today is Sunday, use today
    if today.weekday() == 6:
        d = today
    return d


def future_date(days_ahead=7):
    """Return a date in the future."""
    return date.today() + timedelta(days=days_ahead)
