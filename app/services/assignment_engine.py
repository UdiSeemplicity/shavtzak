import random
from datetime import date, datetime, timedelta
from typing import List, Dict, Optional, NamedTuple, Set
from app.extensions import db
from app.models.soldier import Soldier, SoldierConstraint
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.post import REQUIREMENT_ROLE_MAP, ROLE_POST_RESTRICTIONS

MINIMUM_REST_HOURS = 8
HISTORY_WINDOW_DAYS = 30
WEIGHT_TOTAL_SHIFTS = 10.0
WEIGHT_TYPE_SHIFTS = 5.0
WEIGHT_REST_PER_HOUR = 0.5
WEIGHT_NEGATIVE_PREF = 3.0
WEIGHT_POSITIVE_PREF = 2.0
WEIGHT_POST_REPEAT = 8.0
TIEBREAKER_MAX = 0.5


class SoldierHistory:
    def __init__(self):
        self.total_shift_count = 0
        self.guard_count = 0
        self.patrol_count = 0
        self.post_counts: Dict[int, int] = {}
        self.last_shift_end: Optional[datetime] = None


class AssignmentResult(NamedTuple):
    assigned_count: int
    unassigned_count: int
    unassigned_shifts: List[int]


def compute_role_slots(post, current_assignments):
    """Compute unfilled role slots for a patrol post.

    Returns list of (role_key, count) pairs for roles still needing soldiers.
    Processes most constrained roles first: driver, commander_officer, soldier.
    """
    if not post.role_requirements:
        return []

    # Build remaining counts from requirements
    remaining = {}
    for req in post.role_requirements:
        remaining[req.role] = req.count

    # Deduct already-assigned soldiers, matching to most specific slot first
    for assignment in current_assignments:
        soldier_role = assignment.soldier.role
        matched = False
        # Try specific roles first (driver, commander_officer)
        for req_role in ('driver', 'commander_officer'):
            if req_role in remaining and remaining[req_role] > 0:
                if soldier_role in REQUIREMENT_ROLE_MAP[req_role]:
                    remaining[req_role] -= 1
                    matched = True
                    break
        # Fall back to generic soldier slot
        if not matched and 'soldier' in remaining and remaining['soldier'] > 0:
            remaining['soldier'] -= 1

    # Return unfilled slots in priority order (most constrained first)
    slots = []
    for role_key in ('driver', 'commander_officer', 'soldier'):
        if role_key in remaining and remaining[role_key] > 0:
            slots.append((role_key, remaining[role_key]))
    return slots


def _get_standby_for_patrol(shift_id, week_start, week_end):
    """Find the standby shift linked to a patrol shift."""
    return Shift.query.filter(
        Shift.source_shift_id == shift_id,
        Shift.shift_type == 'standby',
        Shift.date >= week_start,
        Shift.date < week_end,
    ).first()


def assign_week(week_start: date) -> AssignmentResult:
    """Auto-assign soldiers to all unassigned shifts for the given week."""
    week_end = week_start + timedelta(days=7)
    now = datetime.now()

    # Load unassigned, unlocked shifts — EXCLUDE standby (handled separately)
    # Skip shifts that have already ended (in the past)
    shifts = Shift.query.filter(
        Shift.date >= week_start,
        Shift.date < week_end,
        Shift.is_locked == False,
        Shift.shift_type != 'standby',
        Shift.end_time > now,
    ).order_by(Shift.start_time).all()

    # Filter to shifts that still need assignments, with role awareness
    shifts_needing_assignment = []
    for shift in shifts:
        current_assignments = ShiftAssignment.query.filter_by(
            shift_id=shift.id, status='assigned'
        ).all()
        current_count = len(current_assignments)

        if shift.shift_type == 'patrol' and shift.post.role_requirements:
            # Role-based slots for patrol posts
            role_slots = compute_role_slots(shift.post, current_assignments)
            if role_slots:
                shifts_needing_assignment.append((shift, role_slots))
        else:
            # Guard: simple count, any role
            needed = shift.post.soldiers_required - current_count
            if needed > 0:
                shifts_needing_assignment.append((shift, [(None, needed)]))

    # Sort: day by day, patrol before guard within each day, then by start_time
    shifts_needing_assignment.sort(key=lambda x: (
        x[0].date,                        # process each day fully before moving on
        x[0].shift_type != 'patrol',      # patrol first (more constrained)
        x[0].start_time,                  # chronological within type
    ))

    soldiers = Soldier.query.filter_by(is_active=True, is_available=True, is_at_home=False).all()

    # Build history (exclude standby from workload counting)
    history = _build_history(soldiers, week_start)

    # Build constraint index
    constraints = SoldierConstraint.query.filter(
        SoldierConstraint.soldier_id.in_([s.id for s in soldiers]),
    ).all()
    blocked = _build_blocked_intervals(constraints, week_start, week_end)

    # Track assignments made during this run
    assigned_intervals: Dict[int, List[tuple]] = {s.id: [] for s in soldiers}

    # Pre-load existing assignments for overlap checking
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

    assigned_count = 0
    unassigned_shifts = []

    for shift, role_slots in shifts_needing_assignment:
        for role_key, count in role_slots:
            # Determine acceptable soldier roles for this slot
            if role_key is not None:
                acceptable_roles = REQUIREMENT_ROLE_MAP[role_key]
            else:
                acceptable_roles = None  # any role OK

            for _ in range(count):
                best = _find_best_candidate(
                    shift, soldiers, blocked, history, assigned_intervals,
                    acceptable_roles=acceptable_roles,
                )
                if best:
                    assignment = ShiftAssignment(
                        shift_id=shift.id,
                        soldier_id=best.id,
                        assigned_by='auto',
                    )
                    db.session.add(assignment)
                    assigned_intervals[best.id].append((shift.start_time, shift.end_time))

                    # If this is a patrol shift with a linked standby, block that time too
                    if shift.shift_type == 'patrol':
                        standby = _get_standby_for_patrol(shift.id, week_start, week_end)
                        if standby:
                            assigned_intervals[best.id].append(
                                (standby.start_time, standby.end_time)
                            )

                    # Update history in memory
                    history[best.id].total_shift_count += 1
                    if shift.shift_type == 'guard':
                        history[best.id].guard_count += 1
                    else:
                        history[best.id].patrol_count += 1
                    history[best.id].post_counts[shift.post_id] = history[best.id].post_counts.get(shift.post_id, 0) + 1

                    # last_shift_end should include standby time so rest is measured after standby
                    if shift.shift_type == 'patrol':
                        standby_for_rest = _get_standby_for_patrol(shift.id, week_start, week_end)
                        if standby_for_rest:
                            history[best.id].last_shift_end = standby_for_rest.end_time
                        else:
                            history[best.id].last_shift_end = shift.end_time
                    else:
                        history[best.id].last_shift_end = shift.end_time
                    assigned_count += 1
                else:
                    unassigned_shifts.append(shift.id)

    # Flush so patrol assignments are visible to standby mirroring query
    db.session.flush()

    # Mirror patrol assignments to standby shifts
    standby_count = _assign_standby_shifts(week_start, week_end)
    assigned_count += standby_count

    db.session.commit()
    return AssignmentResult(assigned_count, len(unassigned_shifts), unassigned_shifts)


def _assign_standby_shifts(week_start: date, week_end: date) -> int:
    """Copy assignments from patrol shifts to their linked standby shifts."""
    standby_shifts = Shift.query.filter(
        Shift.date >= week_start,
        Shift.date < week_end,
        Shift.shift_type == 'standby',
        Shift.is_locked == False,
        Shift.source_shift_id.isnot(None),
    ).all()

    count = 0
    for standby in standby_shifts:
        # Skip if already has assignments
        existing = ShiftAssignment.query.filter_by(
            shift_id=standby.id, status='assigned'
        ).count()
        if existing > 0:
            continue

        # Copy assignments from the source patrol shift
        source_assignments = ShiftAssignment.query.filter_by(
            shift_id=standby.source_shift_id, status='assigned'
        ).all()

        for sa in source_assignments:
            assignment = ShiftAssignment(
                shift_id=standby.id,
                soldier_id=sa.soldier_id,
                assigned_by='auto',
            )
            db.session.add(assignment)
            count += 1

    return count


def _build_history(soldiers: List[Soldier], week_start: date) -> Dict[int, SoldierHistory]:
    """Build shift history for each soldier from the last N days.
    Excludes standby from workload counting but includes standby end times for rest calc."""
    cutoff = datetime.combine(week_start - timedelta(days=HISTORY_WINDOW_DAYS), datetime.min.time())
    history: Dict[int, SoldierHistory] = {}

    for soldier in soldiers:
        h = SoldierHistory()
        assignments = ShiftAssignment.query.join(Shift).filter(
            ShiftAssignment.soldier_id == soldier.id,
            ShiftAssignment.status == 'assigned',
            Shift.start_time >= cutoff,
        ).all()
        for a in assignments:
            if a.shift.shift_type != 'standby':
                # Count patrol/guard for workload scoring
                h.total_shift_count += 1
                if a.shift.shift_type == 'guard':
                    h.guard_count += 1
                else:
                    h.patrol_count += 1
                # Track per-post counts for diversity
                post_id = a.shift.post_id
                h.post_counts[post_id] = h.post_counts.get(post_id, 0) + 1
            # Always track latest end time (including standby) for rest calculation
            if h.last_shift_end is None or a.shift.end_time > h.last_shift_end:
                h.last_shift_end = a.shift.end_time
        history[soldier.id] = h

    return history


def _build_blocked_intervals(
    constraints: List[SoldierConstraint],
    week_start: date,
    week_end: date,
) -> Dict[int, List[tuple]]:
    """Build blocked time intervals per soldier."""
    blocked: Dict[int, List[tuple]] = {}

    for c in constraints:
        if c.soldier_id not in blocked:
            blocked[c.soldier_id] = []

        if c.constraint_type != 'unavailable':
            continue

        if c.is_recurring and c.day_of_week is not None:
            # Generate blocked intervals for each matching day in the week
            current = week_start
            while current < week_end:
                if current.weekday() == c.day_of_week:
                    start = datetime.combine(current, c.start_time.time())
                    end = datetime.combine(current, c.end_time.time())
                    if end <= start:
                        end += timedelta(days=1)
                    blocked[c.soldier_id].append((start, end))
                current += timedelta(days=1)
        else:
            # One-time constraint
            if c.end_time >= datetime.combine(week_start, datetime.min.time()) and \
               c.start_time < datetime.combine(week_end, datetime.min.time()):
                blocked[c.soldier_id].append((c.start_time, c.end_time))

    return blocked


def _is_blocked(soldier_id: int, shift: Shift, blocked: Dict[int, List[tuple]]) -> bool:
    """Check if soldier is blocked during the shift time."""
    if soldier_id not in blocked:
        return False
    for start, end in blocked[soldier_id]:
        if shift.start_time < end and shift.end_time > start:
            return True
    return False


def _has_overlap(soldier_id: int, shift: Shift, assigned_intervals: Dict[int, List[tuple]]) -> bool:
    """Check if soldier already has an overlapping shift."""
    for start, end in assigned_intervals.get(soldier_id, []):
        if shift.start_time < end and shift.end_time > start:
            return True
    return False


def _has_enough_rest(soldier_id: int, shift: Shift, history: Dict[int, SoldierHistory],
                     assigned_intervals: Dict[int, List[tuple]]) -> bool:
    """Check if soldier has had enough rest before this shift."""
    last_end = history[soldier_id].last_shift_end

    # Also check intervals assigned during this run
    for start, end in assigned_intervals.get(soldier_id, []):
        if last_end is None or end > last_end:
            if end < shift.start_time:
                last_end = end

    if last_end is None:
        return True

    hours_rest = (shift.start_time - last_end).total_seconds() / 3600
    return hours_rest >= MINIMUM_REST_HOURS


def _compute_score(soldier: Soldier, shift: Shift, history_entry: SoldierHistory, post_id: int) -> float:
    """Compute assignment score. Lower = better candidate."""
    score = 0.0
    score += history_entry.total_shift_count * WEIGHT_TOTAL_SHIFTS

    if shift.shift_type == 'guard':
        score += history_entry.guard_count * WEIGHT_TYPE_SHIFTS
    else:
        score += history_entry.patrol_count * WEIGHT_TYPE_SHIFTS

    # Post diversity: penalize repeating the same post
    same_post_count = history_entry.post_counts.get(post_id, 0)
    score += same_post_count * WEIGHT_POST_REPEAT

    if history_entry.last_shift_end and history_entry.last_shift_end < shift.start_time:
        hours_rest = (shift.start_time - history_entry.last_shift_end).total_seconds() / 3600
        score -= min(hours_rest, 48) * WEIGHT_REST_PER_HOUR

    score += random.uniform(0, TIEBREAKER_MAX)
    return score


def _find_best_candidate(
    shift: Shift,
    soldiers: List[Soldier],
    blocked: Dict[int, List[tuple]],
    history: Dict[int, SoldierHistory],
    assigned_intervals: Dict[int, List[tuple]],
    acceptable_roles: Optional[Set[str]] = None,
) -> Optional[Soldier]:
    """Find the best soldier for a shift based on scoring and optional role filter."""
    candidates = []

    post_name = shift.post.name if shift.post else ''

    for soldier in soldiers:
        # Role filter
        if acceptable_roles is not None and soldier.role not in acceptable_roles:
            continue
        # Post restriction: some roles can only serve at specific posts
        if soldier.role in ROLE_POST_RESTRICTIONS:
            allowed_post = ROLE_POST_RESTRICTIONS[soldier.role]
            if allowed_post not in post_name:
                continue
        if _is_blocked(soldier.id, shift, blocked):
            continue
        if _has_overlap(soldier.id, shift, assigned_intervals):
            continue
        if not _has_enough_rest(soldier.id, shift, history, assigned_intervals):
            continue

        score = _compute_score(soldier, shift, history[soldier.id], shift.post_id)
        candidates.append((soldier, score))

    if not candidates:
        return None

    candidates.sort(key=lambda x: x[1])
    return candidates[0][0]
