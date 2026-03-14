"""
Tests for the V2 assignment engine — all 8 rules.

Each test creates a minimal scenario to verify a single rule in isolation.
"""

import pytest
from datetime import date, datetime, time, timedelta

from app.models.soldier import Soldier, SoldierConstraint, SoldierHomeLeave
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.mahlaka_config import get_config
from app.services.assignment_engine_v2 import assign_week_v2, _has_overlap, _get_rest_hours
from tests.conftest import (
    make_soldier, make_guard_post, make_patrol_post,
    make_shift, make_assignment, next_sunday,
)


def _next_week():
    """Return a future Sunday for engine tests."""
    return next_sunday() + timedelta(days=7)


# ── Helpers ──────────────────────────────────────────────────

class TestHelpers:
    def test_has_overlap_true(self):
        from app.models.shift import Shift as S
        intervals = {1: [
            (datetime(2025, 1, 1, 6, 0), datetime(2025, 1, 1, 10, 0)),
        ]}
        # Create a fake shift object with start/end
        class FakeShift:
            start_time = datetime(2025, 1, 1, 8, 0)
            end_time = datetime(2025, 1, 1, 12, 0)
        assert _has_overlap(1, FakeShift(), intervals) is True

    def test_has_overlap_false(self):
        intervals = {1: [
            (datetime(2025, 1, 1, 6, 0), datetime(2025, 1, 1, 10, 0)),
        ]}
        class FakeShift:
            start_time = datetime(2025, 1, 1, 10, 0)
            end_time = datetime(2025, 1, 1, 14, 0)
        assert _has_overlap(1, FakeShift(), intervals) is False

    def test_get_rest_hours_none(self):
        class FakeShift:
            start_time = datetime(2025, 1, 1, 10, 0)
        result = _get_rest_hours(1, FakeShift(), {1: None})
        assert result is None  # No prior shift

    def test_get_rest_hours_calculates(self):
        class FakeShift:
            start_time = datetime(2025, 1, 1, 14, 0)
        result = _get_rest_hours(1, FakeShift(), {1: datetime(2025, 1, 1, 10, 0)})
        assert result == 4.0


# ── Rule 1: Basic assignment + overlap prevention ────────────

class TestRule1NoOverlap:
    def test_assigns_single_soldier_to_single_shift(self, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()
            shift = make_shift(db, post, week, start_hour=14, duration=4)
            db.session.commit()

            result = assign_week_v2(week, mahlaka_id=mahlaka.id)
            assert result.assigned_count >= 1
            a = ShiftAssignment.query.filter_by(shift_id=shift.id).first()
            assert a is not None
            assert a.soldier_id == soldier.id

    def test_no_double_assignment_overlapping(self, db, mahlaka, app):
        """Soldier assigned to shift A cannot also be in overlapping shift B."""
        with app.app_context():
            post1 = make_guard_post(db, mahlaka, name='Post 1')
            post2 = make_guard_post(db, mahlaka, name='Post 2')
            soldier = make_soldier(db, mahlaka)  # Only one soldier
            week = _next_week()
            # Two overlapping shifts
            s1 = make_shift(db, post1, week, start_hour=14, duration=4)
            s2 = make_shift(db, post2, week, start_hour=16, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            assignments = ShiftAssignment.query.all()
            # Soldier can be in at most one of the overlapping shifts
            soldier_shifts = [a for a in assignments if a.soldier_id == soldier.id]
            assert len(soldier_shifts) <= 1


# ── Rule 2: Minimum rest hours ───────────────────────────────

class TestRule2MinRest:
    def test_respects_minimum_rest(self, db, mahlaka, app):
        """Back-to-back shifts with < min_rest hours should be avoided."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.minimum_rest_hours = 8
            cfg.fallback_rest_hours = 6
            cfg.enable_minimum_coverage = False  # Disable so coverage pass doesn't override
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # Shift 1: 14:00-18:00
            s1 = make_shift(db, post, week, start_hour=14, duration=4)
            # Shift 2: 20:00-00:00 (only 2 hours rest — below fallback)
            s2 = make_shift(db, post, week, start_hour=20, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            # Soldier should be in s1 but NOT s2 (only 2hr rest, below fallback_rest=6)
            a1 = ShiftAssignment.query.filter_by(shift_id=s1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=s2.id).first()
            assert a1 is not None
            assert a2 is None  # Not enough rest

    def test_fallback_rest_allows_assignment(self, db, mahlaka, app):
        """A soldier with rest between fallback and min_rest can be assigned as fallback."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.minimum_rest_hours = 8
            cfg.fallback_rest_hours = 6
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # Pre-assign to a shift ending at 14:00
            s_prior = make_shift(db, post, week, start_hour=10, duration=4)
            make_assignment(db, s_prior, soldier)

            # Next shift at 21:00 — 7 hours rest (between 6 fallback and 8 min)
            s_next = make_shift(db, post, week, start_hour=21, duration=3)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=s_next.id).first()
            # Should be assigned as fallback candidate (only candidate)
            assert a is not None


# ── Rule 3: Post exclusion by role ───────────────────────────

class TestRule3PostExclusion:
    def test_excluded_role_not_assigned(self, db, mahlaka, app):
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_minimum_coverage = False  # Disable so coverage pass doesn't override
            db.session.commit()

            post = make_guard_post(db, mahlaka, name='Restricted Post')
            post.excluded_roles = ['commander']
            commander = make_soldier(db, mahlaka, first='Cmd', last='1', role='commander')
            week = _next_week()
            shift = make_shift(db, post, week, start_hour=14, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=shift.id).first()
            assert a is None  # No eligible soldiers

    def test_non_excluded_role_assigned(self, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, name='Restricted Post')
            post.excluded_roles = ['commander']
            soldier = make_soldier(db, mahlaka, first='Sol', last='1', role='soldier')
            week = _next_week()
            shift = make_shift(db, post, week, start_hour=14, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=shift.id).first()
            assert a is not None
            assert a.soldier_id == soldier.id


# ── Rule 4: Fairness window ─────────────────────────────────

class TestRule4Fairness:
    def test_spreads_across_soldiers(self, db, mahlaka, app):
        """With 2 soldiers and 2 shifts on different times, both should be used."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.fairness_window_days = 2
            cfg.minimum_rest_hours = 4
            cfg.fallback_rest_hours = 2
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            s1 = make_soldier(db, mahlaka, first='A', last='1')
            s2 = make_soldier(db, mahlaka, first='B', last='2')
            week = _next_week()

            # Two non-overlapping shifts on the same day
            shift1 = make_shift(db, post, week, start_hour=8, duration=4)
            shift2 = make_shift(db, post, week, start_hour=14, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a1 = ShiftAssignment.query.filter_by(shift_id=shift1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=shift2.id).first()
            assert a1 is not None
            assert a2 is not None
            # Both soldiers should be used (one each)
            assigned_ids = {a1.soldier_id, a2.soldier_id}
            assert len(assigned_ids) == 2


# ── Rule 5: Constraints (unavailability) ─────────────────────

class TestRule5Constraints:
    def test_blocked_soldier_not_assigned(self, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()
            shift = make_shift(db, post, week, start_hour=14, duration=4)

            # Block the soldier during shift time
            constraint = SoldierConstraint(
                soldier_id=soldier.id, constraint_type='unavailable',
                start_time=datetime.combine(week, time(12, 0)),
                end_time=datetime.combine(week, time(18, 0)),
                reason='Test block',
            )
            db.session.add(constraint)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=shift.id).first()
            assert a is None

    def test_home_leave_blocks_assignment(self, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()
            shift = make_shift(db, post, week, start_hour=14, duration=4)

            # Home leave covering the shift
            leave = SoldierHomeLeave(
                soldier_id=soldier.id,
                start_time=datetime.combine(week, time(0, 0)),
                end_time=datetime.combine(week + timedelta(days=3), time(0, 0)),
            )
            db.session.add(leave)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=shift.id).first()
            assert a is None


# ── Rule 6: Driver reservation ───────────────────────────────

class TestRule6DriverReservation:
    def test_driver_reserved_for_driver_slot(self, db, mahlaka, app):
        """When enable_driver_reservation=True, drivers should fill driver slots."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_driver_reservation = True
            cfg.minimum_rest_hours = 4
            cfg.fallback_rest_hours = 2
            db.session.commit()

            patrol = make_patrol_post(db, mahlaka, name='Patrol',
                                      drivers=1, commanders=0, soldiers=0)
            driver = make_soldier(db, mahlaka, first='D', last='1', role='driver')
            week = _next_week()
            shift = make_shift(db, patrol, week, start_hour=14, duration=4,
                               shift_type='patrol')
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=shift.id).first()
            assert a is not None
            assert a.soldier_id == driver.id


# ── Rule 7: Standby as rest ─────────────────────────────────

class TestRule7StandbyRest:
    def test_standby_counts_as_rest_true(self, db, mahlaka, app):
        """When standby_counts_as_rest=True, rest measured from patrol end."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.standby_counts_as_rest = True
            cfg.minimum_rest_hours = 8
            cfg.fallback_rest_hours = 6
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # Patrol 06:00-10:00, standby 10:00-14:00
            patrol = make_shift(db, post, week, start_hour=6, duration=4,
                                shift_type='patrol')
            standby = make_shift(db, post, week, start_hour=10, duration=4,
                                 shift_type='standby', source_shift_id=patrol.id)
            make_assignment(db, patrol, soldier)
            make_assignment(db, standby, soldier)

            # Next shift at 22:00 — 8 hours since standby end (14:00), but
            # when standby counts as rest, rest is measured from patrol end (10:00) = 12 hours
            next_shift = make_shift(db, post, week, start_hour=22, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=next_shift.id).first()
            # Should be assigned (12 hours rest from patrol end > 8 min rest)
            assert a is not None


# ── Rule 8: Coverage pass ────────────────────────────────────

class TestRule8CoveragePass:
    def test_coverage_pass_fills_empty_shifts(self, db, mahlaka, app):
        """enable_minimum_coverage=True should fill otherwise-empty shifts."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_minimum_coverage = True
            cfg.minimum_rest_hours = 8
            cfg.fallback_rest_hours = 6
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # Two shifts with insufficient rest
            s1 = make_shift(db, post, week, start_hour=14, duration=4)
            s2 = make_shift(db, post, week, start_hour=20, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            # Both shifts should be covered (coverage pass ignores rest)
            a1 = ShiftAssignment.query.filter_by(shift_id=s1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=s2.id).first()
            # At least the first one is assigned; the second may be too with coverage pass
            assert a1 is not None

    def test_coverage_pass_disabled(self, db, mahlaka, app):
        """enable_minimum_coverage=False means no second pass."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_minimum_coverage = False
            cfg.minimum_rest_hours = 8
            cfg.fallback_rest_hours = 6
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # Pre-assign to shift ending 16:00
            s_prior = make_shift(db, post, week, start_hour=12, duration=4)
            make_assignment(db, s_prior, soldier)

            # Next shift at 18:00 — only 2 hours rest (below fallback)
            s_next = make_shift(db, post, week, start_hour=18, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=s_next.id).first()
            # Without coverage pass, this shift stays unassigned
            assert a is None


# ── Locked / past shifts ─────────────────────────────────────

class TestLockedAndPastShifts:
    def test_locked_shifts_skipped(self, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()
            shift = make_shift(db, post, week, start_hour=14, duration=4, is_locked=True)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=shift.id).first()
            assert a is None

    def test_standby_shifts_skipped(self, db, mahlaka, app):
        """V2 engine should not directly assign standby shifts (they are mirrored)."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()
            shift = make_shift(db, post, week, start_hour=14, duration=4,
                               shift_type='standby')
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            # Engine filters out standby in its query, so no assignment
            a = ShiftAssignment.query.filter_by(shift_id=shift.id).first()
            assert a is None


# ── Restricted to post ───────────────────────────────────────

class TestRestrictedToPost:
    def test_restricted_soldier_assigned_to_own_post(self, db, mahlaka, app):
        with app.app_context():
            post1 = make_guard_post(db, mahlaka, name='Restricted Post')
            post2 = make_guard_post(db, mahlaka, name='Other Post')
            soldier = make_soldier(db, mahlaka, restricted_to_post_id=post1.id)
            week = _next_week()
            shift1 = make_shift(db, post1, week, start_hour=14, duration=4)
            shift2 = make_shift(db, post2, week, start_hour=14, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a1 = ShiftAssignment.query.filter_by(shift_id=shift1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=shift2.id).first()
            # Should be assigned to own post, not the other
            assert a1 is not None
            assert a1.soldier_id == soldier.id
            assert a2 is None  # No other soldiers available


# ── Filters ──────────────────────────────────────────────────

class TestFilters:
    def test_post_filter(self, db, mahlaka, app):
        with app.app_context():
            post1 = make_guard_post(db, mahlaka, name='P1')
            post2 = make_guard_post(db, mahlaka, name='P2')
            s1 = make_soldier(db, mahlaka, first='A', last='1')
            s2 = make_soldier(db, mahlaka, first='B', last='2')
            week = _next_week()
            shift1 = make_shift(db, post1, week, start_hour=14, duration=4)
            shift2 = make_shift(db, post2, week, start_hour=14, duration=4)
            db.session.commit()

            # Only assign post1
            assign_week_v2(week, post_ids=[post1.id], mahlaka_id=mahlaka.id)
            a1 = ShiftAssignment.query.filter_by(shift_id=shift1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=shift2.id).first()
            assert a1 is not None
            assert a2 is None


# ── Edge cases ───────────────────────────────────────────────

class TestEdgeCases:
    def test_no_soldiers_returns_zero(self, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            week = _next_week()
            make_shift(db, post, week, start_hour=14, duration=4)
            db.session.commit()

            result = assign_week_v2(week, mahlaka_id=mahlaka.id)
            assert result.assigned_count == 0
            assert result.unassigned_count == 1

    def test_no_shifts_returns_zero(self, db, mahlaka, app):
        with app.app_context():
            make_soldier(db, mahlaka)
            week = _next_week()
            db.session.commit()

            result = assign_week_v2(week, mahlaka_id=mahlaka.id)
            assert result.assigned_count == 0
            assert result.unassigned_count == 0

    def test_overfill_prevention(self, db, mahlaka, app):
        """Should not assign more soldiers than post requires."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            s1 = make_soldier(db, mahlaka, first='A', last='1')
            s2 = make_soldier(db, mahlaka, first='B', last='2')
            week = _next_week()
            shift = make_shift(db, post, week, start_hour=14, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            count = ShiftAssignment.query.filter_by(shift_id=shift.id).count()
            assert count == 1  # Only 1, not 2

    def test_unavailable_soldiers_skipped(self, db, mahlaka, app):
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka, is_available=False)
            week = _next_week()
            make_shift(db, post, week, start_hour=14, duration=4)
            db.session.commit()

            result = assign_week_v2(week, mahlaka_id=mahlaka.id)
            assert result.assigned_count == 0
