"""Tests for soldier CRUD, constraints, and home leave."""

import pytest
from datetime import datetime, date, timedelta

from app.models.soldier import Soldier, SoldierConstraint, SoldierHomeLeave
from app.models.assignment import ShiftAssignment
from tests.conftest import (
    make_soldier, make_guard_post, make_shift, make_assignment, future_date,
)


class TestSoldierList:
    def test_list_soldiers(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            make_soldier(db, mahlaka, first='Avi', last='Cohen')
            make_soldier(db, mahlaka, first='Ben', last='Levy')
            db.session.commit()
            resp = client.get('/soldiers/')
            assert resp.status_code == 200
            assert 'Avi' in resp.data.decode()
            assert 'Ben' in resp.data.decode()


class TestSoldierCreate:
    def test_create_soldier(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            resp = client.post('/soldiers/new', data={
                'first_name': 'David',
                'last_name': 'Israeli',
                'role': 'driver',
                'phone': '0501234567',
                'notes': 'Test note',
            }, follow_redirects=True)
            assert resp.status_code == 200
            s = Soldier.query.filter_by(first_name='David').first()
            assert s is not None
            assert s.last_name == 'Israeli'
            assert s.role == 'driver'
            assert s.mahlaka_id == mahlaka.id


class TestSoldierEdit:
    def test_edit_soldier(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka, first='Old', last='Name')
            db.session.commit()
            resp = client.post(f'/soldiers/{s.id}/edit', data={
                'first_name': 'New',
                'last_name': 'Name',
                'role': 'commander',
            }, follow_redirects=True)
            assert resp.status_code == 200
            s_updated = Soldier.query.get(s.id)
            assert s_updated.first_name == 'New'
            assert s_updated.role == 'commander'


class TestSoldierDelete:
    def test_soft_delete_marks_inactive(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka)
            db.session.commit()
            resp = client.post(f'/soldiers/{s.id}/delete', follow_redirects=True)
            assert resp.status_code == 200
            s_deleted = db.session.get(Soldier, s.id)
            assert s_deleted.is_active is False

    def test_delete_removes_assignments(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka)
            post = make_guard_post(db, mahlaka)
            d = future_date(7)
            shift = make_shift(db, post, d)
            a = make_assignment(db, shift, s)
            db.session.commit()
            assert ShiftAssignment.query.count() == 1

            client.post(f'/soldiers/{s.id}/delete', follow_redirects=True)
            assert ShiftAssignment.query.count() == 0


class TestSoldierConstraints:
    def test_add_constraint(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka)
            db.session.commit()
            start = (datetime.now() + timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')
            end = (datetime.now() + timedelta(days=2)).strftime('%Y-%m-%dT%H:%M')
            resp = client.post(f'/soldiers/{s.id}/constraints/new', data={
                'constraint_type': 'unavailable',
                'start_time': start,
                'end_time': end,
                'reason': 'Test block',
            }, follow_redirects=True)
            assert resp.status_code == 200
            c = SoldierConstraint.query.filter_by(soldier_id=s.id).first()
            assert c is not None
            assert c.reason == 'Test block'

    def test_constraint_removes_conflicting_assignments(
        self, client, logged_in_admin, db, mahlaka, app
    ):
        with app.app_context():
            s = make_soldier(db, mahlaka)
            post = make_guard_post(db, mahlaka)
            d = future_date(3)
            shift = make_shift(db, post, d, start_hour=10, duration=4)
            make_assignment(db, shift, s)
            db.session.commit()
            assert ShiftAssignment.query.count() == 1

            start = datetime.combine(d, datetime.min.time()).strftime('%Y-%m-%dT%H:%M')
            end = datetime.combine(d + timedelta(days=1), datetime.min.time()).strftime('%Y-%m-%dT%H:%M')
            client.post(f'/soldiers/{s.id}/constraints/new', data={
                'constraint_type': 'unavailable',
                'start_time': start,
                'end_time': end,
                'reason': 'Block',
            }, follow_redirects=True)
            assert ShiftAssignment.query.count() == 0

    def test_delete_constraint(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka)
            c = SoldierConstraint(
                soldier_id=s.id, constraint_type='unavailable',
                start_time=datetime.now() + timedelta(days=1),
                end_time=datetime.now() + timedelta(days=2),
                reason='temp',
            )
            db.session.add(c)
            db.session.commit()

            resp = client.post(
                f'/soldiers/{s.id}/constraints/{c.id}/delete',
                follow_redirects=True,
            )
            assert resp.status_code == 200
            assert SoldierConstraint.query.get(c.id) is None


class TestSoldierHomeLeave:
    def test_add_home_leave(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka)
            db.session.commit()
            start = datetime.now().strftime('%Y-%m-%dT%H:%M')
            end = (datetime.now() + timedelta(days=3)).strftime('%Y-%m-%dT%H:%M')
            resp = client.post(f'/soldiers/{s.id}/home-leave', data={
                'start_time': start,
                'end_time': end,
                'reason': 'Vacation',
            }, follow_redirects=True)
            assert resp.status_code == 200
            leave = SoldierHomeLeave.query.filter_by(soldier_id=s.id).first()
            assert leave is not None

    def test_delete_home_leave(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka)
            leave = SoldierHomeLeave(
                soldier_id=s.id,
                start_time=datetime.now(),
                end_time=datetime.now() + timedelta(days=3),
                reason='test',
            )
            db.session.add(leave)
            db.session.commit()

            resp = client.post(
                f'/soldiers/{s.id}/home-leave/{leave.id}/delete',
                follow_redirects=True,
            )
            assert resp.status_code == 200
            assert SoldierHomeLeave.query.get(leave.id) is None

    def test_quick_block(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka)
            db.session.commit()
            start = (date.today() + timedelta(days=1)).isoformat()
            end = (date.today() + timedelta(days=3)).isoformat()
            resp = client.post(f'/soldiers/{s.id}/quick-block', data={
                'block_start': start,
                'block_end': end,
                'reason': 'Quick block',
            }, follow_redirects=True)
            assert resp.status_code == 200
            c = SoldierConstraint.query.filter_by(soldier_id=s.id).first()
            assert c is not None
