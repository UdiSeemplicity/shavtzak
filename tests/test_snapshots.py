"""Tests for database snapshots (full backup/restore)."""

import json
import pytest
from datetime import date, datetime, time, timedelta
from flask import g

from app.models.snapshot import DbSnapshot
from app.models.soldier import Soldier, SoldierConstraint
from app.models.post import Post, PostRoleRequirement
from app.models.shift import Shift, ShiftTemplate
from app.models.assignment import ShiftAssignment
from tests.conftest import (
    make_soldier, make_guard_post, make_patrol_post,
    make_shift, make_assignment, future_date,
)


class TestDbSnapshot:
    def test_create_snapshot(self, set_tenant, db, mahlaka, app):
        with set_tenant(mahlaka.id):
            post = make_guard_post(db, mahlaka, name='Snapshot Post')
            soldier = make_soldier(db, mahlaka, first='Snap', last='Test')
            db.session.commit()

            snapshot = DbSnapshot.create_snapshot('Test Backup', 'For testing')
            assert snapshot.id is not None
            assert snapshot.name == 'Test Backup'

            counts = snapshot.get_counts()
            assert counts['soldiers'] >= 1
            assert counts['posts'] >= 1

    def test_restore_snapshot(self, set_tenant, db, mahlaka, app):
        with set_tenant(mahlaka.id):
            # Create data
            post = make_guard_post(db, mahlaka, name='Will Survive')
            soldier = make_soldier(db, mahlaka, first='Survive', last='Test')
            d = future_date(7)
            shift = make_shift(db, post, d)
            make_assignment(db, shift, soldier)
            db.session.commit()

            # Snapshot
            snapshot = DbSnapshot.create_snapshot('Before Delete', '')

            # Nuke everything
            ShiftAssignment.query.delete()
            Shift.query.delete()
            Soldier.query.delete()
            Post.query.delete()
            db.session.commit()
            assert Soldier.query.count() == 0
            assert Post.query.count() == 0

            # Restore
            counts = DbSnapshot.restore_snapshot(snapshot.id)
            assert counts['soldiers'] >= 1
            assert counts['posts'] >= 1
            assert Soldier.query.count() >= 1
            assert Post.query.count() >= 1
            assert Shift.query.count() >= 1
            assert ShiftAssignment.query.count() >= 1

    def test_snapshot_preserves_excluded_roles(self, set_tenant, db, mahlaka, app):
        with set_tenant(mahlaka.id):
            post = make_guard_post(db, mahlaka, name='Excl Post')
            post.excluded_roles = ['commander', 'officer']
            db.session.commit()

            snapshot = DbSnapshot.create_snapshot('Excl Test', '')
            data = json.loads(snapshot.data)
            posts_data = data['posts']
            found = [p for p in posts_data if p['name'] == 'Excl Post']
            assert len(found) == 1
            assert found[0]['excluded_roles'] == '["commander", "officer"]'


class TestSnapshotRoutes:
    def test_list_snapshots(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            resp = client.get('/snapshots/')
            assert resp.status_code == 200

    def test_create_snapshot_route(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            resp = client.post('/snapshots/create', data={
                'name': 'Route Test',
                'description': 'Created via route',
            }, follow_redirects=True)
            assert resp.status_code == 200
            s = DbSnapshot.query.filter_by(name='Route Test').first()
            assert s is not None
