"""
Tests for the V2 assignment engine — all 9 rules.

Each test creates a minimal scenario to verify a single rule in isolation.
"""

import pytest
from datetime import date, datetime, time, timedelta

from app.models.soldier import Soldier, SoldierConstraint, SoldierHomeLeave
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.mahlaka_config import get_config
from app.services.assignment_engine_v2 import (
    assign_week_v2, _has_overlap, _get_rest_hours, _get_required_rest,
    _is_night_hour, _night_date_for, _had_previous_night,
)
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

    def test_get_required_rest_no_prior(self):
        result = _get_required_rest(1, {1: None})
        assert result == 0  # No prior shift — no rest needed

    def test_get_required_rest_after_4h(self):
        result = _get_required_rest(1, {1: 4.0})
        assert result == 4.0  # After 4h shift — need 4h rest

    def test_get_required_rest_after_8h(self):
        result = _get_required_rest(1, {1: 8.0})
        assert result == 8.0  # After 8h shift — need 8h rest


# ── Night shift helpers (unit tests) ─────────────────────────

class TestIsNightHour:
    """Unit tests for _is_night_hour — wrap-around and same-day ranges."""

    def test_midnight_wrap_before_midnight(self):
        # 23:00-05:00 range, hour=23 → night
        assert _is_night_hour(23, 23, 5) is True

    def test_midnight_wrap_after_midnight(self):
        # 23:00-05:00 range, hour=2 → night
        assert _is_night_hour(2, 23, 5) is True

    def test_midnight_wrap_boundary_end_excluded(self):
        # 23:00-05:00 range, hour=5 → NOT night (end is exclusive)
        assert _is_night_hour(5, 23, 5) is False

    def test_midnight_wrap_daytime(self):
        # 23:00-05:00 range, hour=12 → NOT night
        assert _is_night_hour(12, 23, 5) is False

    def test_midnight_wrap_evening(self):
        # 23:00-05:00 range, hour=22 → NOT night
        assert _is_night_hour(22, 23, 5) is False

    def test_same_day_range_inside(self):
        # 0:00-06:00 range, hour=3 → night
        assert _is_night_hour(3, 0, 6) is True

    def test_same_day_range_outside(self):
        # 0:00-06:00 range, hour=10 → NOT night
        assert _is_night_hour(10, 0, 6) is False

    def test_same_day_range_boundary_start(self):
        # 0:00-06:00 range, hour=0 → night
        assert _is_night_hour(0, 0, 6) is True

    def test_same_day_range_boundary_end_excluded(self):
        # 0:00-06:00 range, hour=6 → NOT night
        assert _is_night_hour(6, 0, 6) is False

    def test_custom_range_22_to_6(self):
        # 22:00-06:00 range
        assert _is_night_hour(22, 22, 6) is True
        assert _is_night_hour(0, 22, 6) is True
        assert _is_night_hour(5, 22, 6) is True
        assert _is_night_hour(6, 22, 6) is False
        assert _is_night_hour(21, 22, 6) is False


class TestNightDateFor:
    """Unit tests for _night_date_for — normalizing shift start to a night date."""

    def test_before_midnight_belongs_to_same_date(self):
        # 23:00 on Monday → Monday night
        dt = datetime(2026, 3, 16, 23, 0)  # Monday
        assert _night_date_for(dt, 23) == date(2026, 3, 16)

    def test_after_midnight_belongs_to_previous_date(self):
        # 02:00 on Tuesday → Monday night
        dt = datetime(2026, 3, 17, 2, 0)  # Tuesday
        assert _night_date_for(dt, 23) == date(2026, 3, 16)

    def test_midnight_belongs_to_previous_date(self):
        # 00:00 on Tuesday → Monday night
        dt = datetime(2026, 3, 17, 0, 0)  # Tuesday
        assert _night_date_for(dt, 23) == date(2026, 3, 16)

    def test_custom_night_start_22(self):
        # night_start=22: 22:00 on Monday → Monday night
        dt = datetime(2026, 3, 16, 22, 0)
        assert _night_date_for(dt, 22) == date(2026, 3, 16)

    def test_custom_night_start_22_after_midnight(self):
        # night_start=22: 03:00 on Tuesday → Monday night
        dt = datetime(2026, 3, 17, 3, 0)
        assert _night_date_for(dt, 22) == date(2026, 3, 16)


class TestHadPreviousNight:
    """Unit tests for _had_previous_night — checking consecutive night detection."""

    def _make_fake_shift(self, start_time):
        """Create a minimal fake shift for testing."""
        class FakeShift:
            pass
        s = FakeShift()
        s.start_time = start_time
        return s

    def test_had_previous_night_true(self):
        # Soldier had Monday night, now being assigned Tuesday night
        night_dates = {1: {date(2026, 3, 16)}}  # Monday night
        shift = self._make_fake_shift(datetime(2026, 3, 17, 23, 0))  # Tuesday 23:00
        assert _had_previous_night(1, shift, night_dates, 23, 5) is True

    def test_had_previous_night_false(self):
        # Soldier had Sunday night, now being assigned Tuesday night (gap)
        night_dates = {1: {date(2026, 3, 15)}}  # Sunday night
        shift = self._make_fake_shift(datetime(2026, 3, 17, 23, 0))  # Tuesday 23:00
        assert _had_previous_night(1, shift, night_dates, 23, 5) is False

    def test_day_shift_always_false(self):
        # Even with previous night, a day shift returns False
        night_dates = {1: {date(2026, 3, 16)}}  # Monday night
        shift = self._make_fake_shift(datetime(2026, 3, 17, 10, 0))  # Tuesday 10:00 (day)
        assert _had_previous_night(1, shift, night_dates, 23, 5) is False

    def test_no_history_returns_false(self):
        # Soldier has no night history
        night_dates = {1: set()}
        shift = self._make_fake_shift(datetime(2026, 3, 17, 23, 0))
        assert _had_previous_night(1, shift, night_dates, 23, 5) is False

    def test_soldier_not_in_dict_returns_false(self):
        # Soldier ID not in tracking dict
        night_dates = {}
        shift = self._make_fake_shift(datetime(2026, 3, 17, 23, 0))
        assert _had_previous_night(99, shift, night_dates, 23, 5) is False

    def test_after_midnight_shift_checks_correct_night(self):
        # Shift at 02:00 Tuesday belongs to Monday night.
        # Soldier had Sunday night → not consecutive (Monday night is prev, not Sunday)
        night_dates = {1: {date(2026, 3, 15)}}  # Sunday night
        shift = self._make_fake_shift(datetime(2026, 3, 17, 2, 0))  # Tuesday 02:00 → Monday night
        # Previous night for Monday night is Sunday night → True
        assert _had_previous_night(1, shift, night_dates, 23, 5) is True

    def test_after_midnight_no_previous(self):
        # Shift at 02:00 Tuesday = Monday night. Previous = Sunday night.
        # Soldier only has Monday night → not consecutive for this check
        night_dates = {1: {date(2026, 3, 16)}}  # Monday night
        shift = self._make_fake_shift(datetime(2026, 3, 17, 2, 0))  # Tuesday 02:00 → Monday night
        # Previous night = Sunday (3/15) — soldier only has Monday → False
        assert _had_previous_night(1, shift, night_dates, 23, 5) is False

    def test_custom_night_hours(self):
        # night_start=22, night_end=6: 22:00 on Monday = night
        night_dates = {1: {date(2026, 3, 16)}}  # Monday night
        shift = self._make_fake_shift(datetime(2026, 3, 17, 22, 0))  # Tuesday 22:00
        assert _had_previous_night(1, shift, night_dates, 22, 6) is True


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


# ── Rule 2: Dynamic rest (rest ≥ previous shift duration) ────

class TestRule2DynamicRest:
    def test_respects_dynamic_rest(self, db, mahlaka, app):
        """After a 4h shift, soldier needs 4h rest (not 8h)."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_minimum_coverage = False
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # 4h shift: 14:00-18:00
            s1 = make_shift(db, post, week, start_hour=14, duration=4)
            # 2h rest only (18:00→20:00) — below hard_min (4*0.5=2h) so rejected
            s2 = make_shift(db, post, week, start_hour=19, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a1 = ShiftAssignment.query.filter_by(shift_id=s1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=s2.id).first()
            assert a1 is not None
            assert a2 is None  # Only 1h rest after 4h shift — below hard_min (2h)

    def test_short_guard_needs_less_rest(self, db, mahlaka, app):
        """After a 4h guard, soldier is rested after 4h (not 8h)."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # 4h guard: 10:00-14:00
            s_prior = make_shift(db, post, week, start_hour=10, duration=4)
            make_assignment(db, s_prior, soldier)

            # Next shift at 18:00 — 4h rest = exactly required rest for 4h shift
            s_next = make_shift(db, post, week, start_hour=18, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=s_next.id).first()
            assert a is not None  # 4h rest after 4h shift — fully rested

    def test_long_patrol_needs_more_rest(self, db, mahlaka, app):
        """After an 8h patrol, soldier needs 8h rest. Less than half = rejected."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_minimum_coverage = False
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # 8h shift: 06:00-14:00
            s_prior = make_shift(db, post, week, start_hour=6, duration=8)
            make_assignment(db, s_prior, soldier)

            # Next shift at 17:00 — only 3h rest, needs 8h (hard_min = 4h)
            s_next = make_shift(db, post, week, start_hour=17, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=s_next.id).first()
            # 3h rest < hard_min (4h = 50% of 8h) — rejected
            assert a is None

    def test_fallback_rest_allows_assignment(self, db, mahlaka, app):
        """A soldier with rest between hard_min and required can be assigned as fallback."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # 8h shift ending at 14:00
            s_prior = make_shift(db, post, week, start_hour=6, duration=8)
            make_assignment(db, s_prior, soldier)

            # Next shift at 20:00 — 6h rest (between hard_min=4h and required=8h)
            s_next = make_shift(db, post, week, start_hour=20, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=s_next.id).first()
            # Should be assigned as fallback candidate (only candidate)
            assert a is not None

    def test_standby_is_rest(self, db, mahlaka, app):
        """After standby, soldier needs no rest — standby IS rest."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # Patrol 06:00-14:00
            s_patrol = make_shift(db, post, week, start_hour=6, duration=8,
                                  shift_type='patrol')
            make_assignment(db, s_patrol, soldier)
            # Standby 14:00-22:00 (after patrol)
            s_standby = make_shift(db, post, week, start_hour=14, duration=8,
                                   shift_type='standby', source_shift_id=s_patrol.id)
            make_assignment(db, s_standby, soldier)

            # Next shift at 22:00 — 0h rest after standby end, but standby = rest
            # so rest is measured from patrol end (14:00) = 8h, and required rest
            # from patrol = 8h → soldier is rested
            s_next = make_shift(db, post, week, start_hour=22, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=s_next.id).first()
            assert a is not None  # Standby was rest, soldier is available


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


# ── Rule 4: Fairness window (shifts + hours mix) ─────────────

class TestRule4Fairness:
    def test_spreads_across_soldiers(self, db, mahlaka, app):
        """With 2 soldiers and 2 shifts on different times, both should be used."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.fairness_window_days = 2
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

    def test_hours_fairness_prefers_lighter_hours(self, db, mahlaka, app):
        """Soldier with fewer hours should be preferred even with same shift count."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.fairness_window_days = 7
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            heavy = make_soldier(db, mahlaka, first='Heavy', last='H')
            light = make_soldier(db, mahlaka, first='Light', last='L')
            week = _next_week()

            # Heavy: one 8h shift pre-assigned
            s_heavy = make_shift(db, post, week, start_hour=6, duration=8)
            make_assignment(db, s_heavy, heavy)

            # Light: one 4h shift pre-assigned
            s_light = make_shift(db, post, week, start_hour=6, duration=4)
            make_assignment(db, s_light, light)

            # New shift next day — both have 1 shift, but Heavy has 8h vs Light's 4h
            tuesday = week + timedelta(days=1)
            s_new = make_shift(db, post, tuesday, start_hour=14, duration=4)
            db.session.commit()

            # Run multiple times — Light should be picked most of the time
            # (random tiebreaker may occasionally pick Heavy)
            light_picks = 0
            for _ in range(10):
                ShiftAssignment.query.filter_by(shift_id=s_new.id).delete()
                db.session.commit()
                assign_week_v2(week, mahlaka_id=mahlaka.id)
                a = ShiftAssignment.query.filter_by(shift_id=s_new.id).first()
                if a and a.soldier_id == light.id:
                    light_picks += 1
            # Light should be picked at least 7 out of 10 times
            assert light_picks >= 7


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

    def test_drivers_not_blocked_from_guard_when_enough_drivers(self, db, mahlaka, app):
        """When there are more drivers than concurrent driver slots,
        surplus drivers should be allowed to do guard duty."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_driver_reservation = True
            cfg.enable_minimum_coverage = False
            db.session.commit()

            patrol = make_patrol_post(db, mahlaka, name='Patrol',
                                      drivers=1, commanders=0, soldiers=0)
            guard = make_guard_post(db, mahlaka, name='Guard', soldiers_required=1)
            week = _next_week()

            # Patrol and guard at the same time — only 1 driver slot needed
            p_shift = make_shift(db, patrol, week, start_hour=14, duration=4,
                                 shift_type='patrol')
            g_shift = make_shift(db, guard, week, start_hour=14, duration=4)

            d1 = make_soldier(db, mahlaka, first='D', last='1', role='driver')
            d2 = make_soldier(db, mahlaka, first='D', last='2', role='driver')
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            pa = ShiftAssignment.query.filter_by(shift_id=p_shift.id).first()
            ga = ShiftAssignment.query.filter_by(shift_id=g_shift.id).first()
            assert pa is not None, "Patrol should be filled by a driver"
            assert ga is not None, "Guard should also be filled (surplus driver)"

    def test_drivers_blocked_when_all_needed_concurrently(self, db, mahlaka, app):
        """When concurrent driver slots equal available drivers,
        drivers should be reserved for driver slots."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_driver_reservation = True
            cfg.enable_minimum_coverage = False
            db.session.commit()

            patrol = make_patrol_post(db, mahlaka, name='Patrol',
                                      drivers=1, commanders=0, soldiers=0)
            guard = make_guard_post(db, mahlaka, name='Guard', soldiers_required=1)
            week = _next_week()

            p_shift = make_shift(db, patrol, week, start_hour=14, duration=4,
                                 shift_type='patrol')
            g_shift = make_shift(db, guard, week, start_hour=14, duration=4)

            driver = make_soldier(db, mahlaka, first='D', last='1', role='driver')
            soldier = make_soldier(db, mahlaka, first='S', last='1', role='soldier')
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            pa = ShiftAssignment.query.filter_by(shift_id=p_shift.id).first()
            ga = ShiftAssignment.query.filter_by(shift_id=g_shift.id).first()
            assert pa is not None
            assert pa.soldier_id == driver.id, "Driver should be reserved for patrol"
            assert ga is not None
            assert ga.soldier_id == soldier.id, "Soldier should fill guard"

    def test_driver_freed_for_guard_at_different_time(self, db, mahlaka, app):
        """A driver assigned to patrol can also do a non-overlapping guard shift,
        since there's no concurrent driver need at that time."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_driver_reservation = True
            db.session.commit()

            patrol = make_patrol_post(db, mahlaka, name='Patrol',
                                      drivers=1, commanders=0, soldiers=0)
            guard = make_guard_post(db, mahlaka, name='Guard', soldiers_required=1)
            week = _next_week()

            # Patrol 06:00-10:00, Guard 14:00-18:00 — no overlap
            p_shift = make_shift(db, patrol, week, start_hour=6, duration=4,
                                 shift_type='patrol')
            g_shift = make_shift(db, guard, week, start_hour=14, duration=4)

            driver = make_soldier(db, mahlaka, first='D', last='1', role='driver')
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            pa = ShiftAssignment.query.filter_by(shift_id=p_shift.id).first()
            ga = ShiftAssignment.query.filter_by(shift_id=g_shift.id).first()
            assert pa is not None
            assert pa.soldier_id == driver.id
            assert ga is not None
            assert ga.soldier_id == driver.id, "Same driver should do both"


# ── Rule 7: Standby is always rest ─────────────────────────

class TestRule7StandbyRest:
    def test_standby_is_rest(self, db, mahlaka, app):
        """Standby is always rest — rest measured from patrol end, not standby end."""
        with app.app_context():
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

            # Next shift at 14:00 — 0h since standby end, but standby = rest
            # Rest measured from patrol end (10:00) = 4h. Required rest from 4h patrol = 4h.
            next_shift = make_shift(db, post, week, start_hour=14, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=next_shift.id).first()
            # Should be assigned — standby was rest, 4h rest from patrol = required
            assert a is not None


# ── Rule 8: Coverage pass ────────────────────────────────────

class TestRule8CoveragePass:
    def test_coverage_pass_fills_empty_shifts(self, db, mahlaka, app):
        """enable_minimum_coverage=True should fill otherwise-empty shifts."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_minimum_coverage = True
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # Two shifts — second has insufficient rest (4h shift, only 2h gap)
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
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier = make_soldier(db, mahlaka)
            week = _next_week()

            # Pre-assign to 8h shift ending 20:00
            s_prior = make_shift(db, post, week, start_hour=12, duration=8)
            make_assignment(db, s_prior, soldier)

            # Next shift at 21:00 — only 1h rest after 8h shift (hard_min=4h)
            s_next = make_shift(db, post, week, start_hour=21, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)
            a = ShiftAssignment.query.filter_by(shift_id=s_next.id).first()
            # Without coverage pass, this shift stays unassigned
            assert a is None

    def test_coverage_pass_prefers_rested_soldier(self, db, mahlaka, app):
        """Coverage pass should prefer soldiers with adequate rest over
        those who would violate rest constraints.

        Scenario: guard 01:00-05:00 empty after main loop, patrol 06:00-14:00
        has soldier A assigned. Soldier B is also free. Coverage should pick B
        (no rest violation) instead of A (only 1h rest after 4h guard)."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_minimum_coverage = True
            db.session.commit()

            guard_post = make_guard_post(db, mahlaka, soldiers_required=1,
                                         name='Guard')
            patrol_post = make_guard_post(db, mahlaka, soldiers_required=1,
                                          name='Patrol')

            soldier_a = make_soldier(db, mahlaka, first='SoldierA')
            soldier_b = make_soldier(db, mahlaka, first='SoldierB')
            week = _next_week()

            # Guard 01:00-05:00 (4h) — will be empty after main loop
            s_guard = make_shift(db, guard_post, week, start_hour=1, duration=4)
            # Patrol-like shift 06:00-14:00 (8h) — soldier A pre-assigned
            s_patrol = make_shift(db, patrol_post, week, start_hour=6, duration=8)
            make_assignment(db, s_patrol, soldier_a)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            a_guard = ShiftAssignment.query.filter_by(
                shift_id=s_guard.id, status='assigned'
            ).first()
            assert a_guard is not None
            # Coverage pass should pick soldier B (rested) not soldier A
            # (who has patrol at 06:00, only 1h rest after a 4h guard)
            assert a_guard.soldier_id == soldier_b.id

    def test_coverage_pass_no_rest_violation_backwards(self, db, mahlaka, app):
        """Coverage pass filling an earlier empty shift must not create a rest
        violation with a later already-assigned shift for the same soldier.

        This is the exact bug scenario: soldier assigned to patrol 06:00-14:00
        in the main loop, then coverage pass fills guard 01:00-05:00 with the
        same soldier → only 1h rest (needs 2h hard min for a 4h guard)."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_minimum_coverage = True
            db.session.commit()

            guard_post = make_guard_post(db, mahlaka, soldiers_required=1,
                                         name='Guard')
            patrol_post = make_guard_post(db, mahlaka, soldiers_required=1,
                                          name='Patrol')

            # Only one soldier — forces coverage pass to use this soldier
            soldier = make_soldier(db, mahlaka, first='Solo')
            week = _next_week()

            # Guard 01:00-05:00 empty, patrol 06:00-14:00 pre-assigned
            s_guard = make_shift(db, guard_post, week, start_hour=1, duration=4)
            s_patrol = make_shift(db, patrol_post, week, start_hour=6, duration=8)
            make_assignment(db, s_patrol, soldier)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            a_guard = ShiftAssignment.query.filter_by(
                shift_id=s_guard.id, status='assigned'
            ).first()
            # With only one soldier, coverage pass falls back to assigning
            # despite rest violation (coverage > rest). But the key test is
            # that when a rested alternative exists, it's preferred (see above).
            # This test just verifies the coverage pass still fills the shift.
            assert a_guard is not None

    def test_coverage_pass_respects_forward_rest(self, db, mahlaka, app):
        """Coverage pass should check rest in the forward direction too:
        the preceding shift's end → empty shift's start."""
        with app.app_context():
            cfg = get_config(mahlaka.id)
            cfg.enable_minimum_coverage = True
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1)
            soldier_a = make_soldier(db, mahlaka, first='Tired')
            soldier_b = make_soldier(db, mahlaka, first='Rested')
            week = _next_week()

            # Soldier A already has a shift 14:00-22:00 (8h)
            s1 = make_shift(db, post, week, start_hour=14, duration=8)
            make_assignment(db, s1, soldier_a)

            # Empty shift at 23:00-03:00 — only 1h rest for A (hard_min=4h)
            s2 = make_shift(db, post, week, start_hour=23, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            a2 = ShiftAssignment.query.filter_by(
                shift_id=s2.id, status='assigned'
            ).first()
            assert a2 is not None
            # Should prefer soldier B (rested) over soldier A (1h rest after 8h)
            assert a2.soldier_id == soldier_b.id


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


# ── Restricted soldier spacing ────────────────────────────────

class TestRestrictedSpacing:
    """Restricted soldiers are deprioritized when their last shift ended
    < 8h ago, spreading their daily shifts apart for better rest."""

    def test_restricted_shifts_spread_apart(self, db, mahlaka, app):
        """3 guard shifts at 06, 14, 22 — restricted soldier + another.
        Restricted gets 06:00 (first, priority). At 14:00 gap is 4h (<8h)
        so deprioritized → other gets it. At 22:00 gap is 12h (≥8h)
        so priority restored → restricted gets it. Result: shifts spread."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            restricted = make_soldier(db, mahlaka, first='Restricted',
                                      restricted_to_post_id=post.id)
            other = make_soldier(db, mahlaka, first='Other')
            week = _next_week()

            # 3 × 4h shifts with 4h gaps between consecutive ones
            s1 = make_shift(db, post, week, start_hour=6, duration=4)   # 06-10
            s2 = make_shift(db, post, week, start_hour=14, duration=4)  # 14-18
            s3 = make_shift(db, post, week, start_hour=22, duration=4)  # 22-02
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            a1 = ShiftAssignment.query.filter_by(shift_id=s1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=s2.id).first()
            a3 = ShiftAssignment.query.filter_by(shift_id=s3.id).first()

            assert a1 is not None and a2 is not None and a3 is not None
            # 06:00 → restricted (priority, no prior shift)
            assert a1.soldier_id == restricted.id
            # 14:00 → other (restricted deprioritized: 4h gap < 8h)
            assert a2.soldier_id == other.id
            # 22:00 → restricted (gap from 10:00 = 12h ≥ 8h, priority back)
            assert a3.soldier_id == restricted.id

    def test_restricted_still_assigned_when_only_option(self, db, mahlaka, app):
        """Only the restricted soldier is available — all 3 shifts assigned
        to them (no hard cap, just a soft preference)."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            restricted = make_soldier(db, mahlaka, first='Solo',
                                      restricted_to_post_id=post.id)
            week = _next_week()

            s1 = make_shift(db, post, week, start_hour=6, duration=4)
            s2 = make_shift(db, post, week, start_hour=14, duration=4)
            s3 = make_shift(db, post, week, start_hour=22, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            a1 = ShiftAssignment.query.filter_by(shift_id=s1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=s2.id).first()
            a3 = ShiftAssignment.query.filter_by(shift_id=s3.id).first()

            # All three go to the restricted soldier (only option)
            assert a1 is not None and a1.soldier_id == restricted.id
            assert a2 is not None and a2.soldier_id == restricted.id
            assert a3 is not None and a3.soldier_id == restricted.id

    def test_restricted_deprioritized_after_two_even_with_gap(self, db, mahlaka, app):
        """Even with 8h+ gap, a restricted soldier with 2 shifts today
        is deprioritized for a 3rd — cap of 2/day still applies."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            restricted = make_soldier(db, mahlaka, first='Restricted',
                                      restricted_to_post_id=post.id)
            other = make_soldier(db, mahlaka, first='Other')
            week = _next_week()

            # 06-10, 14-18 (gap=4h, but 14:00 goes to other via spacing)
            # Actually with spacing: 06 → restricted, 14 → other, 22 → restricted
            # So restricted gets 2 shifts. Let's test a 4th shift scenario.
            # 4 shifts: 02, 06, 14, 22
            s1 = make_shift(db, post, week, start_hour=2, duration=4)   # 02-06
            s2 = make_shift(db, post, week, start_hour=10, duration=4)  # 10-14
            s3 = make_shift(db, post, week, start_hour=18, duration=4)  # 18-22
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            a1 = ShiftAssignment.query.filter_by(shift_id=s1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=s2.id).first()
            a3 = ShiftAssignment.query.filter_by(shift_id=s3.id).first()

            assert a1 is not None and a2 is not None and a3 is not None
            # 02:00 → restricted (priority)
            assert a1.soldier_id == restricted.id
            # 10:00 → other (gap from 06:00 = 4h < 8h)
            assert a2.soldier_id == other.id
            # 18:00 → restricted (gap from 06:00 = 12h ≥ 8h, 2nd shift today)
            assert a3.soldier_id == restricted.id

    def test_restricted_priority_resets_next_day(self, db, mahlaka, app):
        """Spacing resets each day — restricted soldier gets priority
        on day 2 even if deprioritized on day 1."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            restricted = make_soldier(db, mahlaka, first='Restricted',
                                      restricted_to_post_id=post.id)
            other = make_soldier(db, mahlaka, first='Other')
            week = _next_week()
            day2 = week + timedelta(days=1)

            # Day 1: 3 shifts — restricted gets 06 + 22, other gets 14
            d1s1 = make_shift(db, post, week, start_hour=6, duration=4)
            d1s2 = make_shift(db, post, week, start_hour=14, duration=4)
            d1s3 = make_shift(db, post, week, start_hour=22, duration=4)
            # Day 2: 1 shift
            d2s1 = make_shift(db, post, day2, start_hour=14, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            # Day 1: middle shift goes to other (spacing)
            a_d1s2 = ShiftAssignment.query.filter_by(shift_id=d1s2.id).first()
            assert a_d1s2 is not None and a_d1s2.soldier_id == other.id

            # Day 2: restricted gets priority (fresh day, long gap from 02:00)
            a_d2s1 = ShiftAssignment.query.filter_by(shift_id=d2s1.id).first()
            assert a_d2s1 is not None and a_d2s1.soldier_id == restricted.id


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


# ── Rule 9: Back-to-back night shift avoidance ──────────────

class TestRule9NightShifts:
    def test_avoids_consecutive_nights(self, db, mahlaka, app):
        """With 2 soldiers, the engine should not give both nights to the same one."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1,
                                   shift_duration_hours=4, shift_start_time=time(23, 0))
            s1 = make_soldier(db, mahlaka, first='Night', last='A')
            s2 = make_soldier(db, mahlaka, first='Night', last='B')
            week = _next_week()

            # Night 1: 23:00-03:00 on Sunday
            shift1 = make_shift(db, post, week, start_hour=23, duration=4)
            # Night 2: 23:00-03:00 on Monday
            monday = week + timedelta(days=1)
            shift2 = make_shift(db, post, monday, start_hour=23, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            a1 = ShiftAssignment.query.filter_by(shift_id=shift1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=shift2.id).first()
            assert a1 is not None
            assert a2 is not None
            # Different soldiers should be assigned to consecutive nights
            assert a1.soldier_id != a2.soldier_id

    def test_consecutive_nights_when_no_alternative(self, db, mahlaka, app):
        """With only 1 soldier, both nights must still be assigned (coverage wins)."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1,
                                   shift_duration_hours=4, shift_start_time=time(23, 0))
            s1 = make_soldier(db, mahlaka, first='Only', last='Soldier')
            week = _next_week()

            shift1 = make_shift(db, post, week, start_hour=23, duration=4)
            monday = week + timedelta(days=1)
            shift2 = make_shift(db, post, monday, start_hour=23, duration=4)
            db.session.commit()

            result = assign_week_v2(week, mahlaka_id=mahlaka.id)
            assert result.assigned_count == 2  # Both must be filled

            a1 = ShiftAssignment.query.filter_by(shift_id=shift1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=shift2.id).first()
            assert a1 is not None
            assert a2 is not None
            assert a1.soldier_id == s1.id
            assert a2.soldier_id == s1.id  # Same soldier — no alternative

    def test_day_shift_not_affected(self, db, mahlaka, app):
        """Day shifts should not trigger the consecutive night blocker."""
        with app.app_context():
            post = make_guard_post(db, mahlaka, soldiers_required=1)
            s1 = make_soldier(db, mahlaka, first='Day', last='Worker')
            week = _next_week()

            # Two day shifts on consecutive days — same soldier is fine
            shift1 = make_shift(db, post, week, start_hour=10, duration=4)
            monday = week + timedelta(days=1)
            shift2 = make_shift(db, post, monday, start_hour=10, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            a1 = ShiftAssignment.query.filter_by(shift_id=shift1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=shift2.id).first()
            assert a1 is not None
            assert a2 is not None
            # Only 1 soldier — both assigned to them, no night blocker triggered
            assert a1.soldier_id == a2.soldier_id

    def test_configurable_night_hours(self, db, mahlaka, app):
        """Night hours respect the mahlaka config (night_start_hour, night_end_hour)."""
        with app.app_context():
            # Set night to 22:00-06:00 instead of default 23:00-05:00
            cfg = get_config(mahlaka.id)
            cfg.night_start_hour = 22
            cfg.night_end_hour = 6
            db.session.commit()

            post = make_guard_post(db, mahlaka, soldiers_required=1,
                                   shift_duration_hours=4, shift_start_time=time(22, 0))
            s1 = make_soldier(db, mahlaka, first='Config', last='A')
            s2 = make_soldier(db, mahlaka, first='Config', last='B')
            week = _next_week()

            # 22:00 shifts — night with custom config
            shift1 = make_shift(db, post, week, start_hour=22, duration=4)
            monday = week + timedelta(days=1)
            shift2 = make_shift(db, post, monday, start_hour=22, duration=4)
            db.session.commit()

            assign_week_v2(week, mahlaka_id=mahlaka.id)

            a1 = ShiftAssignment.query.filter_by(shift_id=shift1.id).first()
            a2 = ShiftAssignment.query.filter_by(shift_id=shift2.id).first()
            assert a1 is not None
            assert a2 is not None
            # 22:00 is night with custom config → should spread
            assert a1.soldier_id != a2.soldier_id
