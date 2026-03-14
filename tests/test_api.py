"""Tests for JSON API endpoints."""

import json
import pytest
from datetime import datetime, date, time, timedelta

from app.models.soldier import Soldier, SoldierHomeLeave
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from tests.conftest import (
    make_soldier, make_guard_post, make_patrol_post,
    make_shift, make_assignment, future_date,
)


def json_post(client, url, data):
    return client.post(url, data=json.dumps(data), content_type='application/json')


def json_patch(client, url, data):
    return client.patch(url, data=json.dumps(data), content_type='application/json')


def json_delete(client, url, data):
    return client.delete(url, data=json.dumps(data), content_type='application/json')


# ── Soldiers API ──────────────────────────────────────────────

class TestSoldierAPI:
    def test_list_soldiers_json(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            make_soldier(db, mahlaka, first='Avi', last='Cohen')
            db.session.commit()
            resp = client.get('/api/soldiers')
            assert resp.status_code == 200
            data = resp.get_json()
            assert len(data) == 1
            assert data[0]['full_name'] == 'Avi Cohen'

    def test_toggle_availability(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka)
            db.session.commit()
            assert s.is_available is True
            resp = json_patch(client, f'/api/soldiers/{s.id}/availability', {})
            assert resp.status_code == 200
            assert resp.get_json()['is_available'] is False

    def test_toggle_at_home_creates_leave(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka)
            db.session.commit()
            resp = json_patch(client, f'/api/soldiers/{s.id}/at-home', {})
            assert resp.status_code == 200
            assert resp.get_json()['is_at_home'] is True
            leaves = SoldierHomeLeave.query.filter_by(soldier_id=s.id).all()
            assert len(leaves) == 1

    def test_toggle_at_home_return(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka, is_at_home=True)
            leave = SoldierHomeLeave(
                soldier_id=s.id,
                start_time=datetime.now() - timedelta(days=1),
                end_time=datetime.now() + timedelta(days=6),
            )
            db.session.add(leave)
            db.session.commit()

            resp = json_patch(client, f'/api/soldiers/{s.id}/at-home', {})
            assert resp.status_code == 200
            assert resp.get_json()['is_at_home'] is False

    def test_unauthenticated_api_returns_401(self, client, db, mahlaka, app):
        with app.app_context():
            resp = client.get('/api/soldiers')
            assert resp.status_code == 401


# ── Assignment API ────────────────────────────────────────────

class TestAssignmentAPI:
    def test_create_assignment(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=2)
            d = future_date(7)
            shift = make_shift(db, post, d)
            soldier = make_soldier(db, mahlaka)
            db.session.commit()

            resp = json_post(client, '/api/assignments', {
                'shift_id': shift.id,
                'soldier_id': soldier.id,
            })
            assert resp.status_code == 201
            assert resp.get_json()['status'] == 'assigned'

    def test_create_assignment_rejects_full_shift(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            d = future_date(7)
            shift = make_shift(db, post, d)
            s1 = make_soldier(db, mahlaka, first='A', last='One')
            s2 = make_soldier(db, mahlaka, first='B', last='Two')
            make_assignment(db, shift, s1)
            db.session.commit()

            resp = json_post(client, '/api/assignments', {
                'shift_id': shift.id,
                'soldier_id': s2.id,
            })
            assert resp.status_code == 400

    def test_delete_assignment(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            d = future_date(7)
            shift = make_shift(db, post, d)
            soldier = make_soldier(db, mahlaka)
            a = make_assignment(db, shift, soldier)
            db.session.commit()

            resp = client.delete(f'/api/assignments/{a.id}')
            assert resp.status_code == 200
            assert ShiftAssignment.query.get(a.id) is None

    def test_swap_assignments(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=2)
            d = future_date(7)
            shift1 = make_shift(db, post, d, start_hour=6)
            shift2 = make_shift(db, post, d, start_hour=10)
            s1 = make_soldier(db, mahlaka, first='A', last='1')
            s2 = make_soldier(db, mahlaka, first='B', last='2')
            a1 = make_assignment(db, shift1, s1)
            a2 = make_assignment(db, shift2, s2)
            db.session.commit()

            resp = json_post(client, '/api/assignments/swap', {
                'assignment_id_1': a1.id,
                'assignment_id_2': a2.id,
            })
            assert resp.status_code == 200
            a1_updated = ShiftAssignment.query.get(a1.id)
            a2_updated = ShiftAssignment.query.get(a2.id)
            assert a1_updated.soldier_id == s2.id
            assert a2_updated.soldier_id == s1.id


# ── Shift Lock/Sync API ──────────────────────────────────────

class TestShiftAPI:
    def test_toggle_lock(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            d = future_date(7)
            shift = make_shift(db, post, d)
            db.session.commit()
            assert shift.is_locked is False

            resp = json_patch(client, f'/api/shifts/{shift.id}/lock', {})
            assert resp.status_code == 200
            assert resp.get_json()['is_locked'] is True

            resp2 = json_patch(client, f'/api/shifts/{shift.id}/lock', {})
            assert resp2.get_json()['is_locked'] is False

    def test_sync_standby(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            d = future_date(7)
            patrol = make_shift(db, post, d, start_hour=6, duration=4,
                                shift_type='patrol')
            standby = make_shift(db, post, d, start_hour=10, duration=4,
                                 shift_type='standby', source_shift_id=patrol.id)
            soldier = make_soldier(db, mahlaka)
            make_assignment(db, patrol, soldier)
            db.session.commit()

            resp = json_post(client, f'/api/shifts/{standby.id}/sync-standby', {})
            assert resp.status_code == 200
            assert resp.get_json()['assignments_copied'] == 1
            # Standby should now have the same soldier
            sa = ShiftAssignment.query.filter_by(shift_id=standby.id).first()
            assert sa.soldier_id == soldier.id

    def test_sync_standby_rejects_non_standby(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            d = future_date(7)
            shift = make_shift(db, post, d)
            db.session.commit()
            resp = json_post(client, f'/api/shifts/{shift.id}/sync-standby', {})
            assert resp.status_code == 400


# ── Bulk Operations ───────────────────────────────────────────

class TestBulkAPI:
    def test_bulk_delete_shifts(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            d = future_date(7)
            s1 = make_shift(db, post, d, start_hour=6)
            s2 = make_shift(db, post, d, start_hour=10)
            db.session.commit()
            assert Shift.query.count() == 2

            resp = json_delete(client, '/api/shifts/bulk', {
                'shift_ids': [s1.id, s2.id],
            })
            assert resp.status_code == 200
            assert Shift.query.count() == 0

    def test_bulk_lock(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            d = future_date(7)
            s1 = make_shift(db, post, d, start_hour=6)
            s2 = make_shift(db, post, d, start_hour=10)
            db.session.commit()

            resp = json_patch(client, '/api/shifts/bulk/lock', {
                'shift_ids': [s1.id, s2.id],
                'is_locked': True,
            })
            assert resp.status_code == 200
            assert Shift.query.get(s1.id).is_locked is True
            assert Shift.query.get(s2.id).is_locked is True

    def test_bulk_clear_assignments(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=2)
            d = future_date(7)
            shift = make_shift(db, post, d)
            s1 = make_soldier(db, mahlaka, first='A', last='1')
            s2 = make_soldier(db, mahlaka, first='B', last='2')
            make_assignment(db, shift, s1)
            make_assignment(db, shift, s2)
            db.session.commit()
            assert ShiftAssignment.query.count() == 2

            resp = json_delete(client, '/api/shifts/bulk/assignments', {
                'shift_ids': [shift.id],
            })
            assert resp.status_code == 200
            assert ShiftAssignment.query.count() == 0

    def test_bulk_send_home(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s1 = make_soldier(db, mahlaka, first='A', last='1')
            s2 = make_soldier(db, mahlaka, first='B', last='2')
            db.session.commit()

            start = (datetime.now() + timedelta(hours=1)).isoformat()
            end = (datetime.now() + timedelta(days=3)).isoformat()
            resp = json_post(client, '/api/soldiers/bulk/send-home', {
                'soldier_ids': [s1.id, s2.id],
                'start_time': start,
                'end_time': end,
                'reason': 'Group leave',
            })
            assert resp.status_code == 200
            assert resp.get_json()['sent_home'] == 2

    def test_bulk_return_home(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            s = make_soldier(db, mahlaka, is_at_home=True)
            leave = SoldierHomeLeave(
                soldier_id=s.id,
                start_time=datetime.now() - timedelta(days=1),
                end_time=datetime.now() + timedelta(days=5),
            )
            db.session.add(leave)
            db.session.commit()

            resp = json_post(client, '/api/soldiers/bulk/return-home', {
                'soldier_ids': [s.id],
            })
            assert resp.status_code == 200
            assert resp.get_json()['returned'] == 1

    def test_bulk_change_times(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            d = future_date(7)
            shift = make_shift(db, post, d, start_hour=6, duration=4)
            db.session.commit()

            resp = json_patch(client, '/api/shifts/bulk/times', {
                'shift_ids': [shift.id],
                'start_time': '08:00',
                'end_time': '12:00',
            })
            assert resp.status_code == 200
            s = Shift.query.get(shift.id)
            assert s.start_time.hour == 8
            assert s.end_time.hour == 12


# ── Available Soldiers ────────────────────────────────────────

class TestAvailableSoldiers:
    def test_excludes_already_assigned(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=2)
            d = future_date(7)
            shift = make_shift(db, post, d)
            s1 = make_soldier(db, mahlaka, first='Assigned', last='One')
            s2 = make_soldier(db, mahlaka, first='Free', last='Two')
            make_assignment(db, shift, s1)
            db.session.commit()

            resp = client.get(f'/api/shifts/{shift.id}/available-soldiers')
            assert resp.status_code == 200
            data = resp.get_json()
            soldier_ids = [s['id'] for s in data['soldiers']]
            assert s1.id not in soldier_ids
            assert s2.id in soldier_ids
