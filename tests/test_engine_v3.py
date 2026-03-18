"""
Tests for the V3 assignment engine — Rule 11 balance optimization.

V3 runs V2 first, then applies post-assignment swap optimization
to balance hours across soldiers.
"""

import pytest
from datetime import date, datetime, time, timedelta

from app.models.soldier import Soldier, SoldierConstraint
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.services.assignment_engine_v3 import assign_week_v3
from tests.conftest import (
    make_soldier, make_guard_post, make_patrol_post,
    make_shift, make_assignment, next_sunday,
)


def _next_week():
    """Return a future Sunday for engine tests."""
    return next_sunday() + timedelta(days=7)


class TestV3BackwardCompatibility:
    """V3 should produce valid results for simple scenarios (V2 baseline)."""

    def test_single_soldier_single_shift(self, db, mahlaka):
        """One soldier, one shift — V3 assigns it."""
        s = make_soldier(db, mahlaka, first='Only')
        post = make_guard_post(db, mahlaka)
        week = _next_week()
        make_shift(db, post, week, start_hour=8, duration=4)
        db.session.commit()

        result = assign_week_v3(week, mahlaka_id=mahlaka.id)
        assert result.assigned_count >= 1
        assert result.unassigned_count == 0

    def test_two_soldiers_two_shifts(self, db, mahlaka):
        """Two soldiers, two non-overlapping shifts — both get assigned."""
        s1 = make_soldier(db, mahlaka, first='A')
        s2 = make_soldier(db, mahlaka, first='B')
        post = make_guard_post(db, mahlaka)
        week = _next_week()
        make_shift(db, post, week, start_hour=8, duration=4)
        make_shift(db, post, week, start_hour=14, duration=4)
        db.session.commit()

        result = assign_week_v3(week, mahlaka_id=mahlaka.id)
        assert result.assigned_count >= 2

    def test_respects_dynamic_rest(self, db, mahlaka):
        """V3 should not violate dynamic rest constraints."""
        s1 = make_soldier(db, mahlaka, first='A')
        s2 = make_soldier(db, mahlaka, first='B')
        post = make_guard_post(db, mahlaka)
        week = _next_week()
        # Two shifts 2h apart, each 4h — need 2h rest minimum (50% of 4h)
        make_shift(db, post, week, start_hour=6, duration=4)
        make_shift(db, post, week, start_hour=12, duration=4)
        db.session.commit()

        result = assign_week_v3(week, mahlaka_id=mahlaka.id)
        assert result.assigned_count >= 2


class TestRule11Optimization:
    """Test the swap-based balance optimization (Rule 11)."""

    def test_rebalances_hours(self, db, mahlaka):
        """V3 should rebalance when greedy gives one soldier too many hours.

        Create 3 soldiers and 4 shifts across 2 days. The greedy pass
        may load one soldier with more hours than others; Rule 11 should
        swap to reduce the spread.
        """
        s1 = make_soldier(db, mahlaka, first='A')
        s2 = make_soldier(db, mahlaka, first='B')
        s3 = make_soldier(db, mahlaka, first='C')
        post = make_guard_post(db, mahlaka)
        week = _next_week()
        day2 = week + timedelta(days=1)

        # 4 shifts: day1 morning, day1 afternoon, day2 morning, day2 afternoon
        make_shift(db, post, week, start_hour=6, duration=4)
        make_shift(db, post, week, start_hour=14, duration=4)
        make_shift(db, post, day2, start_hour=6, duration=4)
        make_shift(db, post, day2, start_hour=14, duration=4)
        db.session.commit()

        result = assign_week_v3(week, mahlaka_id=mahlaka.id)
        assert result.assigned_count >= 4

        # Check that no soldier has more than 2x the hours of the lightest soldier
        soldier_hours = {}
        for asg in ShiftAssignment.query.join(Shift).filter(
            Shift.date >= week,
            Shift.date < week + timedelta(days=7),
            Shift.shift_type != 'standby',
        ).all():
            sid = asg.soldier_id
            hours = (asg.shift.end_time - asg.shift.start_time).total_seconds() / 3600
            soldier_hours[sid] = soldier_hours.get(sid, 0) + hours

        if soldier_hours:
            max_h = max(soldier_hours.values())
            min_h = min(soldier_hours.values())
            # Spread should be reasonable (max 8h difference)
            assert max_h - min_h <= 8

    def test_does_not_swap_locked_shifts(self, db, mahlaka):
        """Locked shifts should not be swapped by Rule 11."""
        s1 = make_soldier(db, mahlaka, first='Heavy')
        s2 = make_soldier(db, mahlaka, first='Light')
        post = make_guard_post(db, mahlaka)
        week = _next_week()

        # Give s1 a locked shift (manual assignment)
        locked = make_shift(db, post, week, start_hour=6, duration=4, is_locked=True)
        make_assignment(db, locked, s1, assigned_by='manual')

        # Two more auto-assignable shifts
        make_shift(db, post, week, start_hour=14, duration=4)
        day2 = week + timedelta(days=1)
        make_shift(db, post, day2, start_hour=6, duration=4)
        db.session.commit()

        result = assign_week_v3(week, mahlaka_id=mahlaka.id)

        # Verify locked shift is still assigned to s1
        locked_asg = ShiftAssignment.query.filter_by(
            shift_id=locked.id, status='assigned'
        ).first()
        assert locked_asg.soldier_id == s1.id

    def test_does_not_swap_manual_assignments(self, db, mahlaka):
        """Manual assignments (assigned_by='manual') should not be swapped."""
        s1 = make_soldier(db, mahlaka, first='A')
        s2 = make_soldier(db, mahlaka, first='B')
        post = make_guard_post(db, mahlaka)
        week = _next_week()

        # Manual assignment on unlocked shift
        manual_shift = make_shift(db, post, week, start_hour=6, duration=4)
        make_assignment(db, manual_shift, s1, assigned_by='manual')

        make_shift(db, post, week, start_hour=14, duration=4)
        db.session.commit()

        result = assign_week_v3(week, mahlaka_id=mahlaka.id)

        # Manual assignment should still be on s1
        manual_asg = ShiftAssignment.query.filter_by(
            shift_id=manual_shift.id, status='assigned'
        ).first()
        assert manual_asg.soldier_id == s1.id

    def test_does_not_swap_to_blocked_soldier(self, db, mahlaka):
        """Rule 11 should not swap a shift to a soldier who is blocked."""
        s1 = make_soldier(db, mahlaka, first='Heavy')
        s2 = make_soldier(db, mahlaka, first='Blocked')
        s3 = make_soldier(db, mahlaka, first='Light')
        post = make_guard_post(db, mahlaka)
        week = _next_week()

        # Block s2 for the whole week
        constraint = SoldierConstraint(
            soldier_id=s2.id,
            constraint_type='unavailable',
            start_time=datetime.combine(week, time(0, 0)),
            end_time=datetime.combine(week + timedelta(days=7), time(0, 0)),
        )
        db.session.add(constraint)

        make_shift(db, post, week, start_hour=6, duration=4)
        make_shift(db, post, week, start_hour=14, duration=4)
        day2 = week + timedelta(days=1)
        make_shift(db, post, day2, start_hour=6, duration=4)
        db.session.commit()

        result = assign_week_v3(week, mahlaka_id=mahlaka.id)

        # s2 should have no assignments
        s2_asgs = ShiftAssignment.query.filter_by(
            soldier_id=s2.id, status='assigned'
        ).count()
        assert s2_asgs == 0

    def test_already_balanced(self, db, mahlaka):
        """When hours are already balanced, Rule 11 should not swap anything."""
        s1 = make_soldier(db, mahlaka, first='A')
        s2 = make_soldier(db, mahlaka, first='B')
        post = make_guard_post(db, mahlaka)
        week = _next_week()

        # Two shifts, one per soldier — already balanced
        make_shift(db, post, week, start_hour=6, duration=4)
        day2 = week + timedelta(days=1)
        make_shift(db, post, day2, start_hour=6, duration=4)
        db.session.commit()

        result = assign_week_v3(week, mahlaka_id=mahlaka.id)
        assert result.assigned_count >= 2

        # Both soldiers should have 4h each
        soldier_hours = {}
        for asg in ShiftAssignment.query.join(Shift).filter(
            Shift.date >= week,
            Shift.date < week + timedelta(days=7),
            Shift.shift_type != 'standby',
        ).all():
            sid = asg.soldier_id
            hours = (asg.shift.end_time - asg.shift.start_time).total_seconds() / 3600
            soldier_hours[sid] = soldier_hours.get(sid, 0) + hours

        hours_list = list(soldier_hours.values())
        if len(hours_list) >= 2:
            assert max(hours_list) - min(hours_list) <= 2

    def test_convergence(self, db, mahlaka):
        """V3 should converge (terminate) even with many shifts."""
        soldiers = [make_soldier(db, mahlaka, first=f'S{i}') for i in range(5)]
        post = make_guard_post(db, mahlaka)
        week = _next_week()

        # Create 14 shifts across the week (2 per day)
        for day_offset in range(7):
            d = week + timedelta(days=day_offset)
            make_shift(db, post, d, start_hour=6, duration=4)
            make_shift(db, post, d, start_hour=14, duration=4)
        db.session.commit()

        result = assign_week_v3(week, mahlaka_id=mahlaka.id)
        # Should terminate and assign most/all shifts
        assert result.assigned_count >= 10

    def test_swap_respects_overlap(self, db, mahlaka):
        """Rule 11 should not swap a shift to a soldier who has an overlapping assignment."""
        s1 = make_soldier(db, mahlaka, first='A')
        s2 = make_soldier(db, mahlaka, first='B')
        post = make_guard_post(db, mahlaka)
        week = _next_week()

        # s2 already has a shift at 6-10
        existing = make_shift(db, post, week, start_hour=6, duration=4)
        make_assignment(db, existing, s2)

        # Another shift at 8-12 overlaps s2's existing one
        overlapping = make_shift(db, post, week, start_hour=8, duration=4)
        make_assignment(db, overlapping, s1)

        db.session.commit()

        result = assign_week_v3(week, mahlaka_id=mahlaka.id)

        # s2 should NOT have the overlapping shift
        overlap_asg = ShiftAssignment.query.filter_by(
            shift_id=overlapping.id, status='assigned'
        ).first()
        assert overlap_asg.soldier_id == s1.id
