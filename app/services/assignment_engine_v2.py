"""
Assignment Engine V2 — empty scaffold.

Build your new algorithm here, one constraint at a time.
This function is called when the user selects "אלגוריתם חדש (v2)" in the UI.
"""

from datetime import date, time, timedelta, datetime
from typing import List, Optional

from app.extensions import db
from app.models.soldier import Soldier
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.services.assignment_engine import AssignmentResult


def assign_week_v2(week_start: date, date_from: date = None, date_to: date = None,
                   post_ids: List[int] = None,
                   time_from: time = None, time_to: time = None,
                   mahlaka_id: int = None) -> AssignmentResult:
    """V2 auto-assign — empty scaffold. Add constraints one at a time."""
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

    # --- Load available soldiers ---
    soldiers = Soldier.query.filter_by(is_active=True, is_available=True).all()

    # --- TODO: Add your assignment logic here ---
    # For each shift, pick a soldier and create a ShiftAssignment.
    # Example structure:
    #
    # assigned_count = 0
    # for shift in shifts:
    #     # ... your constraint logic ...
    #     # best = pick_best_soldier(shift, soldiers, ...)
    #     # if best:
    #     #     assignment = ShiftAssignment(shift_id=shift.id, soldier_id=best.id)
    #     #     db.session.add(assignment)
    #     #     assigned_count += 1
    #
    # db.session.commit()

    assigned_count = 0
    total_slots = len(shifts)  # simplified — doesn't account for multi-soldier shifts yet
    unassigned_count = total_slots - assigned_count

    return AssignmentResult(
        assigned_count=assigned_count,
        unassigned_count=unassigned_count,
        unassigned_shifts=[s.id for s in shifts],
    )
