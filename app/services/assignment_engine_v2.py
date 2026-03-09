"""
Assignment Engine V2 — built one constraint at a time.

Rule 1: Basic assignment with overlap prevention.
  - For each shift needing soldiers, assign the first available soldier
  - A soldier cannot be assigned to two overlapping shifts
  - Supports multi-soldier shifts (guard count + patrol role slots)
  - Standby mirrored from patrol automatically

Rule 2: Minimum rest between shifts.
  - 8 hours rest required between shifts
  - Standby (כוננות) counts as rest — rest measured from patrol end, not standby end
  - If no soldier has 8h rest, fallback to 6h minimum
"""

from datetime import date, time, timedelta, datetime
from typing import List, Dict, Optional

from app.extensions import db
from app.models.soldier import Soldier
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.services.assignment_engine import (
    AssignmentResult, compute_role_slots, _assign_standby_shifts,
    _get_standby_for_patrol, DEFAULT_REQUIREMENT_ROLE_MAP,
)

MINIMUM_REST_HOURS = 8
FALLBACK_REST_HOURS = 6


def _has_overlap(soldier_id: int, shift: Shift,
                 assigned_intervals: Dict[int, List[tuple]]) -> bool:
    """Check if soldier already has an overlapping shift."""
    for start, end in assigned_intervals.get(soldier_id, []):
        if shift.start_time < end and shift.end_time > start:
            return True
    return False


def _get_rest_hours(soldier_id: int, shift: Shift,
                    last_shift_end: Dict[int, Optional[datetime]]) -> Optional[float]:
    """Get hours of rest before this shift for a soldier. None if no prior shift."""
    end = last_shift_end.get(soldier_id)
    if end is None:
        return None  # no prior shift — fully rested
    delta = (shift.start_time - end).total_seconds() / 3600
    return delta


def assign_week_v2(week_start: date, date_from: date = None, date_to: date = None,
                   post_ids: List[int] = None,
                   time_from: time = None, time_to: time = None,
                   mahlaka_id: int = None) -> AssignmentResult:
    """V2 auto-assign — Rule 1 + Rule 2."""
    week_end = week_start + timedelta(days=7)
    now = datetime.now()

    # --- Load shifts (same filters as v1) ---
    actual_start = date_from or week_start
    actual_end = (date_to + timedelta(days=1)) if date_to else week_end

    query = Shift.query.filter(
        Shift.date >= actual_start,
        Shift.date < actual_end,
        Shift.is_locked == False,
        Shift.shift_type != 'standby',
        Shift.end_time > now,
    )
    if post_ids:
        query = query.filter(Shift.post_id.in_(post_ids))
    shifts = query.order_by(Shift.start_time).all()

    # Apply time filter
    if time_from or time_to:
        filtered = []
        for s in shifts:
            shift_time = s.start_time.time()
            if time_from and shift_time < time_from:
                continue
            if time_to and shift_time > time_to:
                continue
            filtered.append(s)
        shifts = filtered

    # --- Load role map ---
    if mahlaka_id:
        from app.models.role import get_role_map
        role_map = get_role_map(mahlaka_id)
    else:
        role_map = DEFAULT_REQUIREMENT_ROLE_MAP

    # --- Build shifts needing assignment (with role slots) ---
    shifts_needing_assignment = []
    for shift in shifts:
        current_assignments = ShiftAssignment.query.filter_by(
            shift_id=shift.id, status='assigned'
        ).all()
        current_count = len(current_assignments)

        if shift.shift_type == 'patrol' and shift.post.role_requirements:
            role_slots = compute_role_slots(shift.post, current_assignments, role_map)
            if role_slots:
                shifts_needing_assignment.append((shift, role_slots))
        else:
            needed = shift.post.soldiers_required - current_count
            if needed > 0:
                shifts_needing_assignment.append((shift, [(None, needed)]))

    # Sort chronologically
    shifts_needing_assignment.sort(key=lambda x: (x[0].date, x[0].start_time))

    # --- Load available soldiers ---
    soldiers = Soldier.query.filter_by(is_active=True, is_available=True, is_at_home=False).all()

    # --- Track intervals for overlap detection ---
    assigned_intervals: Dict[int, List[tuple]] = {s.id: [] for s in soldiers}

    # --- Track last shift end for rest calculation ---
    # For patrol: standby counts as rest, so we store patrol end_time (not standby end)
    # For guard: we store guard end_time
    last_shift_end: Dict[int, Optional[datetime]] = {s.id: None for s in soldiers}

    # Pre-load existing assignments
    existing_assignments = ShiftAssignment.query.join(Shift).filter(
        Shift.date >= week_start,
        Shift.date < week_end,
        ShiftAssignment.status == 'assigned',
    ).all()
    for ea in existing_assignments:
        if ea.soldier_id in assigned_intervals:
            assigned_intervals[ea.soldier_id].append(
                (ea.shift.start_time, ea.shift.end_time)
            )
            # Track rest: for patrol, standby counts as rest (use patrol end)
            # For guard/other, use shift end
            shift_end = ea.shift.end_time
            current = last_shift_end[ea.soldier_id]
            if current is None or shift_end > current:
                last_shift_end[ea.soldier_id] = shift_end

    # --- Assignment loop ---
    assigned_count = 0
    unassigned_shifts = []

    for shift, role_slots in shifts_needing_assignment:
        for role_key, count in role_slots:
            # Determine acceptable roles for this slot
            if role_key is not None:
                acceptable_roles = role_map.get(role_key, set())
            else:
                acceptable_roles = None  # any role

            for _ in range(count):
                rested_candidates = []    # 8h+ rest
                fallback_candidates = []  # 6h+ rest

                for soldier in soldiers:
                    # Role filter
                    if acceptable_roles is not None and soldier.role not in acceptable_roles:
                        continue
                    # Rule 1: Overlap check
                    if _has_overlap(soldier.id, shift, assigned_intervals):
                        continue

                    # Rule 2: Rest check
                    rest = _get_rest_hours(soldier.id, shift, last_shift_end)
                    if rest is not None:
                        if rest < FALLBACK_REST_HOURS:
                            continue  # hard minimum — skip completely
                        elif rest < MINIMUM_REST_HOURS:
                            fallback_candidates.append(soldier)
                            continue
                    rested_candidates.append(soldier)

                # Pick from rested first, fallback if empty
                best = None
                if rested_candidates:
                    best = rested_candidates[0]
                elif fallback_candidates:
                    best = fallback_candidates[0]

                if best:
                    assignment = ShiftAssignment(
                        shift_id=shift.id,
                        soldier_id=best.id,
                        assigned_by='auto',
                    )
                    db.session.add(assignment)
                    assigned_intervals[best.id].append((shift.start_time, shift.end_time))

                    # Update last_shift_end for rest tracking
                    # Patrol: standby counts as rest → use patrol end_time
                    # Guard: use guard end_time
                    last_shift_end[best.id] = shift.end_time

                    # Block standby time too for patrol (overlap prevention)
                    if shift.shift_type == 'patrol':
                        standby = _get_standby_for_patrol(shift.id, week_start, week_end)
                        if standby:
                            assigned_intervals[best.id].append(
                                (standby.start_time, standby.end_time)
                            )

                    assigned_count += 1
                else:
                    unassigned_shifts.append(shift.id)

    # Mirror patrol → standby
    db.session.flush()
    standby_count = _assign_standby_shifts(actual_start, actual_end, post_ids)
    assigned_count += standby_count

    db.session.commit()
    return AssignmentResult(assigned_count, len(unassigned_shifts), unassigned_shifts)
