"""
Assignment Engine V3 — V2 + post-assignment balance optimization.

Rules 1-10: Identical to V2 (greedy left-to-right assignment).
Rule 11: Post-assignment swap-based optimization pass.
         After the greedy pass, iterates up to 10 rounds swapping shifts
         from overloaded soldiers to underloaded ones, respecting all hard
         constraints (rest, overlap, role, exclusion, blocks).
         Converges monotonically — each swap strictly reduces the hours spread.
         Stops when spread <= 2h or no improving swap is found.
"""

import logging
from datetime import date, time, timedelta, datetime
from typing import List, Dict, Optional, Set, Tuple

from app.extensions import db
from app.models.soldier import Soldier
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.services.assignment_engine import (
    AssignmentResult, _assign_standby_shifts,
    _is_blocked, _safe_create_assignment,
    DEFAULT_REQUIREMENT_ROLE_MAP,
)
from app.services.assignment_engine_v2 import assign_week_v2

logger = logging.getLogger(__name__)


def assign_week_v3(week_start: date, date_from: date = None, date_to: date = None,
                   post_ids: List[int] = None,
                   time_from: time = None, time_to: time = None,
                   mahlaka_id: int = None) -> AssignmentResult:
    """V3 auto-assign: V2 greedy pass + Rule 11 balance optimization."""

    # Step 1: Run the full V2 engine (Rules 1-10)
    # We call V2 but intercept before commit by using a nested approach:
    # Actually, V2 commits at the end. We'll run V2 first, then optimize.
    result = assign_week_v2(week_start, date_from=date_from, date_to=date_to,
                            post_ids=post_ids, time_from=time_from, time_to=time_to,
                            mahlaka_id=mahlaka_id)

    # Step 2: Run Rule 11 optimization on the committed assignments
    week_end = week_start + timedelta(days=7)
    actual_start = date_from or week_start
    actual_end = (date_to + timedelta(days=1)) if date_to else week_end

    # Load role map
    if mahlaka_id:
        from app.models.role import get_role_map
        role_map = get_role_map(mahlaka_id)
    else:
        role_map = DEFAULT_REQUIREMENT_ROLE_MAP

    # Load configurable night hours
    from app.models.mahlaka_config import get_config
    cfg = get_config(mahlaka_id) if mahlaka_id else None
    night_start = cfg.night_start_hour if cfg else 23
    night_end = cfg.night_end_hour if cfg else 5

    # Load soldiers and blocked intervals
    soldiers = Soldier.query.filter_by(is_active=True, is_available=True).all()
    from app.models.soldier import SoldierConstraint
    constraints = SoldierConstraint.query.filter(
        SoldierConstraint.soldier_id.in_([s.id for s in soldiers]),
    ).all()
    from app.services.assignment_engine import _build_blocked_intervals, _add_home_leave_intervals
    blocked = _build_blocked_intervals(constraints, week_start, week_end)
    _add_home_leave_intervals(blocked, [s.id for s in soldiers], week_start, week_end)

    swap_count = _optimize_balance(
        soldiers, blocked, actual_start, actual_end,
        role_map, night_start, night_end,
    )
    if swap_count:
        logger.info("Rule 11: %d swaps performed", swap_count)

        # Re-mirror standby after swaps
        db.session.flush()
        _assign_standby_shifts(actual_start, actual_end, post_ids)
        db.session.commit()

    return result


def _optimize_balance(soldiers, blocked, actual_start, actual_end,
                      role_map, night_start, night_end, max_rounds=10):
    """Post-assignment balance optimization (Rule 11).

    Swaps shifts from overloaded soldiers to underloaded ones.
    Each swap must respect all hard constraints.
    Converges monotonically — stops when spread <= 2h or no improvement found.
    """
    total_swaps = 0

    for round_num in range(max_rounds):
        # Build current state from DB
        state = _build_swap_state(soldiers, actual_start, actual_end)
        soldier_hours = state['soldier_hours']
        soldier_intervals = state['soldier_intervals']
        soldier_all_intervals = state['soldier_all_intervals']
        soldier_swappable = state['soldier_swappable']

        if not soldier_hours:
            break

        max_h = max(soldier_hours.values())
        min_h = min(soldier_hours.values())
        spread = max_h - min_h

        if spread <= 2.0:
            break  # balanced enough

        # Find overloaded and underloaded soldiers
        overloaded = [sid for sid, h in soldier_hours.items() if h >= max_h - 0.5]
        underloaded = [sid for sid, h in soldier_hours.items() if h <= min_h + 0.5]

        swapped = False
        for from_id in overloaded:
            if swapped:
                break
            for asg in soldier_swappable.get(from_id, []):
                if swapped:
                    break
                shift = asg.shift
                shift_hours = (shift.end_time - shift.start_time).total_seconds() / 3600

                for to_id in underloaded:
                    if to_id == from_id:
                        continue

                    # Would this swap reduce spread?
                    new_from_h = soldier_hours[from_id] - shift_hours
                    new_to_h = soldier_hours[to_id] + shift_hours
                    new_spread = max(new_from_h, new_to_h,
                                     *[h for sid, h in soldier_hours.items()
                                       if sid not in (from_id, to_id)]) - \
                                 min(new_from_h, new_to_h,
                                     *[h for sid, h in soldier_hours.items()
                                       if sid not in (from_id, to_id)])
                    if new_spread >= spread:
                        continue  # not improving

                    # Find the to_soldier object
                    to_soldier = next((s for s in soldiers if s.id == to_id), None)
                    if to_soldier is None:
                        continue

                    # Validate hard constraints
                    if not _can_take_shift(shift, to_soldier, from_id, blocked,
                                          role_map, soldier_intervals,
                                          soldier_all_intervals):
                        continue

                    # Execute the swap
                    db.session.delete(asg)
                    db.session.flush()
                    if _safe_create_assignment(shift.id, to_id):
                        total_swaps += 1
                        swapped = True
                        logger.debug(
                            "Rule 11 round %d: swapped shift %d from soldier %d to %d "
                            "(%.1fh → from=%.1fh, to=%.1fh)",
                            round_num + 1, shift.id, from_id, to_id,
                            shift_hours, new_from_h, new_to_h
                        )
                    else:
                        # Failed to create — rollback delete
                        db.session.rollback()
                    break

        if not swapped:
            break  # no improving swap found — converged

    return total_swaps


def _build_swap_state(soldiers, actual_start, actual_end):
    """Build in-memory state for swap optimization.

    Returns dict with:
    - soldier_hours: {soldier_id: total_non_standby_hours}
    - soldier_intervals: {soldier_id: [(start, end), ...]} non-standby only
    - soldier_all_intervals: {soldier_id: [(start, end), ...]} including standby
    - soldier_swappable: {soldier_id: [ShiftAssignment, ...]} unlocked, non-standby
    """
    soldier_ids = {s.id for s in soldiers}
    soldier_hours: Dict[int, float] = {s.id: 0.0 for s in soldiers}
    soldier_intervals: Dict[int, List[Tuple[datetime, datetime]]] = {s.id: [] for s in soldiers}
    soldier_all_intervals: Dict[int, List[Tuple[datetime, datetime]]] = {s.id: [] for s in soldiers}
    soldier_swappable: Dict[int, List] = {s.id: [] for s in soldiers}

    # Load all assignments in the date range
    assignments = ShiftAssignment.query.join(Shift).filter(
        Shift.date >= actual_start,
        Shift.date < actual_end,
        ShiftAssignment.status == 'assigned',
    ).all()

    for asg in assignments:
        sid = asg.soldier_id
        if sid not in soldier_ids:
            continue

        shift = asg.shift
        soldier_all_intervals[sid].append((shift.start_time, shift.end_time))

        if shift.shift_type != 'standby':
            hours = (shift.end_time - shift.start_time).total_seconds() / 3600
            soldier_hours[sid] += hours
            soldier_intervals[sid].append((shift.start_time, shift.end_time))

            # Swappable: not locked, not manual, auto-assigned
            if not shift.is_locked and asg.assigned_by == 'auto':
                soldier_swappable[sid].append(asg)

    return {
        'soldier_hours': soldier_hours,
        'soldier_intervals': soldier_intervals,
        'soldier_all_intervals': soldier_all_intervals,
        'soldier_swappable': soldier_swappable,
    }


def _can_take_shift(shift, to_soldier, from_soldier_id, blocked, role_map,
                    soldier_intervals, soldier_all_intervals):
    """Check if to_soldier can take a shift from from_soldier.

    Validates all hard constraints:
    - Post exclusion (per-post excluded_roles)
    - Blocked/leave intervals
    - Per-soldier post restriction
    - Overlap (including standby intervals)
    - Rest in both directions (dynamic rest)
    - Patrol role requirements
    """
    # Post exclusion
    if shift.post and to_soldier.role in shift.post.excluded_roles:
        return False

    # Blocked intervals
    if _is_blocked(to_soldier.id, shift, blocked):
        return False

    # Per-soldier post restriction
    if to_soldier.restricted_to_post_id is not None:
        if shift.post_id != to_soldier.restricted_to_post_id:
            return False

    # Overlap check (use all intervals including standby, excluding from_soldier's shift)
    for start, end in soldier_all_intervals.get(to_soldier.id, []):
        if shift.start_time < end and shift.end_time > start:
            return False

    # Dynamic rest check
    if not _rest_ok_for_swap(shift, to_soldier.id, soldier_intervals):
        return False

    # Patrol role check
    if shift.shift_type == 'patrol' and shift.post.role_requirements:
        if not _role_valid_after_swap(shift, from_soldier_id, to_soldier, role_map):
            return False

    return True


def _rest_ok_for_swap(shift, to_soldier_id, soldier_intervals):
    """Check dynamic rest in both directions for a swap.

    Previous shift → this shift: gap >= 50% of previous shift duration.
    This shift → next shift: gap >= 50% of this shift duration.
    """
    shift_duration_h = (shift.end_time - shift.start_time).total_seconds() / 3600

    intervals = sorted(soldier_intervals.get(to_soldier_id, []), key=lambda x: x[0])

    # Find closest previous interval (ends before this shift starts)
    prev_end = None
    prev_duration = None
    for start, end in intervals:
        if end <= shift.start_time:
            prev_end = end
            prev_duration = (end - start).total_seconds() / 3600

    if prev_end is not None and prev_duration is not None:
        gap = (shift.start_time - prev_end).total_seconds() / 3600
        hard_min = prev_duration * 0.5
        if gap < hard_min:
            return False

    # Find closest next interval (starts after this shift ends)
    for start, end in intervals:
        if start >= shift.end_time:
            gap = (start - shift.end_time).total_seconds() / 3600
            hard_min = shift_duration_h * 0.5
            if gap < hard_min:
                return False
            break  # only check the closest next

    return True


def _role_valid_after_swap(shift, from_soldier_id, to_soldier, role_map):
    """For patrol shifts: verify role requirements are still met after swap.

    Simulates the swap (remove from_soldier, add to_soldier) and checks
    that all role slots (driver, commander_officer, soldier) are filled.
    """
    current_assignments = ShiftAssignment.query.filter_by(
        shift_id=shift.id, status='assigned'
    ).all()

    # Simulate: remove from_soldier, add to_soldier
    simulated_roles = []
    for asg in current_assignments:
        if asg.soldier_id == from_soldier_id:
            simulated_roles.append(to_soldier.role)
        else:
            simulated_roles.append(asg.soldier.role)

    # Check each requirement
    remaining_roles = list(simulated_roles)
    for req in shift.post.role_requirements:
        acceptable = role_map.get(req.role, set())
        needed = req.count
        for _ in range(needed):
            found = False
            for i, role in enumerate(remaining_roles):
                if role in acceptable:
                    remaining_roles.pop(i)
                    found = True
                    break
            if not found:
                return False

    return True
