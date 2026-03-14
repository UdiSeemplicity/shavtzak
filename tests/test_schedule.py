"""Tests for schedule operations — generate, clear, auto-assign, snapshots."""

import pytest
from datetime import date, datetime, time, timedelta

from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.snapshot import WeekSnapshot
from app.services.schedule_generator import generate_week_shifts
from tests.conftest import (
    make_guard_post, make_patrol_post, make_shift, make_soldier,
    make_assignment, next_sunday,
)


class TestShiftGeneration:
    def test_generate_creates_shifts(self, db, mahlaka, app):
        """Generate should create 24/duration shifts per day per post."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, shift_duration_hours=4)
            db.session.commit()
            week = next_sunday()
            count = generate_week_shifts(week)
            assert count > 0
            # 4-hour shifts = 6 per day
            shifts = Shift.query.filter_by(post_id=post.id).all()
            # At least some shifts should be created
            assert len(shifts) > 0
            # All shifts should be for this post
            for s in shifts:
                assert s.post_id == post.id

    def test_generate_idempotent(self, db, mahlaka, app):
        """Running generate twice should not duplicate shifts."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, shift_duration_hours=8)
            db.session.commit()
            week = next_sunday()
            count1 = generate_week_shifts(week)
            count2 = generate_week_shifts(week)
            assert count2 == 0  # No new shifts second time

    def test_generate_standby_for_patrol(self, db, mahlaka, app):
        """Patrol with generates_standby should create standby shifts."""
        with app.app_context():
            # Create standby target post
            standby_post = make_guard_post(db, mahlaka, name='כיתת כוננות')
            patrol = make_patrol_post(
                db, mahlaka, name='Patrol',
                generates_standby=True, shift_duration_hours=8,
            )
            db.session.commit()
            week = next_sunday()
            count = generate_week_shifts(week)
            assert count > 0
            standby_shifts = Shift.query.filter_by(shift_type='standby').all()
            assert len(standby_shifts) > 0
            # Each standby should link to a patrol
            for sb in standby_shifts:
                assert sb.source_shift_id is not None

    def test_generate_skips_past_dates(self, db, mahlaka, app):
        """Should not generate shifts for dates before today."""
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            db.session.commit()
            past_week = date.today() - timedelta(days=14)
            count = generate_week_shifts(past_week)
            assert count == 0


class TestScheduleRoutes:
    def test_weekly_view_loads(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            resp = client.get('/schedule/')
            assert resp.status_code == 200

    def test_generate_route(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            db.session.commit()
            week = next_sunday()
            resp = client.post('/schedule/generate', data={
                'week_start': week.isoformat(),
            }, follow_redirects=True)
            assert resp.status_code == 200
            # Should have created a snapshot
            assert WeekSnapshot.query.count() >= 1

    def test_clear_week(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka)
            d = next_sunday()
            make_shift(db, post, d)
            make_shift(db, post, d, start_hour=10)
            db.session.commit()
            assert Shift.query.count() == 2

            resp = client.post('/schedule/clear-week', data={
                'week_start': d.isoformat(),
            }, follow_redirects=True)
            assert resp.status_code == 200
            assert Shift.query.count() == 0

    def test_auto_assign_creates_draft(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            s = make_soldier(db, mahlaka)
            d = next_sunday()
            make_shift(db, post, d, start_hour=14, duration=4)
            db.session.commit()

            resp = client.post('/schedule/auto-assign', data={
                'week_start': d.isoformat(),
            }, follow_redirects=True)
            assert resp.status_code == 200
            # Should have a pending draft
            drafts = WeekSnapshot.query.filter_by(pending_approval=True).all()
            assert len(drafts) >= 1


class TestWeekSnapshot:
    def test_save_and_restore(self, set_tenant, db, mahlaka, app):
        with set_tenant(mahlaka.id):
            post = make_guard_post(db, mahlaka)
            soldier = make_soldier(db, mahlaka)
            d = next_sunday()
            shift = make_shift(db, post, d)
            make_assignment(db, shift, soldier)
            db.session.commit()

            # Save snapshot
            snapshot = WeekSnapshot.save_snapshot(d, 'test')
            assert snapshot.id is not None

            # Clear everything
            ShiftAssignment.query.delete()
            Shift.query.delete()
            db.session.commit()
            assert Shift.query.count() == 0

            # Restore
            count = WeekSnapshot.restore_snapshot(snapshot.id)
            assert count > 0
            assert Shift.query.count() == 1
            assert ShiftAssignment.query.count() == 1

    def test_approve_draft(self, client, logged_in_admin, db, mahlaka, app):
        with app.app_context():
            d = next_sunday()
            snapshot = WeekSnapshot(
                week_start=d, trigger='auto_assign',
                data='[]', pending_approval=True,
                mahlaka_id=mahlaka.id,
            )
            db.session.add(snapshot)
            db.session.commit()

            resp = client.post('/schedule/approve-draft', data={
                'snapshot_id': snapshot.id,
            }, follow_redirects=True)
            assert resp.status_code == 200
            s = WeekSnapshot.query.get(snapshot.id)
            assert s.pending_approval is False

    def test_reject_draft_restores(self, client, logged_in_admin, set_tenant, db, mahlaka, app):
        with set_tenant(mahlaka.id):
            post = make_guard_post(db, mahlaka)
            d = next_sunday()
            shift = make_shift(db, post, d)
            db.session.commit()

            # Save snapshot of current state (1 shift, no assignments)
            snapshot = WeekSnapshot.save_snapshot(d, 'auto_assign')
            snapshot.pending_approval = True
            db.session.commit()

            # Simulate auto-assign adding an assignment
            soldier = make_soldier(db, mahlaka)
            make_assignment(db, shift, soldier)
            db.session.commit()
            assert ShiftAssignment.query.count() == 1

            # Reject should restore to pre-assign state
            resp = client.post('/schedule/reject-draft', data={
                'snapshot_id': snapshot.id,
            }, follow_redirects=True)
            assert resp.status_code == 200
            # Assignments from the draft should be gone
            assert ShiftAssignment.query.count() == 0
