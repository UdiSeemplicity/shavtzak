import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import List, Dict, Optional, NamedTuple, Set
from sqlalchemy.exc import IntegrityError as SAIntegrityError
from app.extensions import db
from app.models.soldier import Soldier, SoldierConstraint, SoldierHomeLeave
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.post import REQUIREMENT_ROLE_MAP as DEFAULT_REQUIREMENT_ROLE_MAP, ROLE_POST_EXCLUSIONS


def _safe_create_assignment(shift_id: int, soldier_id: int,
                            assigned_by: str = 'auto') -> bool:
    """Create a ShiftAssignment, silently skipping duplicates.

    Uses a PostgreSQL SAVEPOINT so that a duplicate key violation only
    rolls back this single insert — the outer transaction stays intact.
    """
    try:
        with db.session.begin_nested():
            asg = ShiftAssignment(
                shift_id=shift_id,
                soldier_id=soldier_id,
                assigned_by=assigned_by,
            )
            db.session.add(asg)
            db.session.flush()
        return True
    except SAIntegrityError:
        return False


# Default values (kept as module-level constants for backward compatibility)
MINIMUM_REST_HOURS = 8
HISTORY_WINDOW_DAYS = 11
WEIGHT_TOTAL_SHIFTS = 10.0
WEIGHT_TYPE_SHIFTS = 5.0
WEIGHT_REST_PER_HOUR = 0.5
WEIGHT_NEGATIVE_PREF = 3.0
WEIGHT_POSITIVE_PREF = 2.0
WEIGHT_POST_REPEAT = 8.0
WEIGHT_POST_CONCENTRATION = 15.0
WEIGHT_RESTRICTED_ROLE = 60.0
WEIGHT_TIRED_PENALTY = 50.0
TIEBREAKER_MAX = 0.5


@dataclass
class SchedulingConfig:
    """Per-mahlaka scheduling configuration. Loaded from DB or defaults."""
    minimum_rest_hours: int = 8
    history_window_days: int = 11
    weight_total_shifts: float = 10.0
    weight_type_shifts: float = 5.0
    weight_rest_per_hour: float = 0.5
    weight_post_repeat: float = 8.0
    weight_post_concentration: float = 15.0
    weight_restricted_role: float = 60.0
    weight_night_shifts: float = 8.0
    weight_tired_penalty: float = 50.0
    weight_same_day_penalty: float = 80.0
    tiebreaker_max: float = 0.5
    standby_counts_as_rest: bool = False
    onboarding_duration_days: int = 7


def _load_scheduling_config(mahlaka_id: Optional[int]) -> SchedulingConfig:
    """Load SchedulingConfig from DB for the given mahlaka, or return defaults."""
    if mahlaka_id is None:
        return SchedulingConfig()
    from app.models.mahlaka_config import get_config
    cfg = get_config(mahlaka_id)
    return SchedulingConfig(
        minimum_rest_hours=cfg.minimum_rest_hours,
        history_window_days=cfg.history_window_days,
        weight_total_shifts=cfg.weight_total_shifts,
        weight_type_shifts=cfg.weight_type_shifts,
        weight_rest_per_hour=cfg.weight_rest_per_hour,
        weight_post_repeat=cfg.weight_post_repeat,
        weight_post_concentration=cfg.weight_post_concentration,
        weight_restricted_role=cfg.weight_restricted_role,
        weight_night_shifts=cfg.weight_night_shifts,
        weight_tired_penalty=cfg.weight_tired_penalty,
        tiebreaker_max=cfg.tiebreaker_max,
        standby_counts_as_rest=cfg.standby_counts_as_rest,
        onboarding_duration_days=cfg.onboarding_duration_days,
    )


class SoldierHistory:
    def __init__(self):
        self.total_shift_count = 0
        self.guard_count = 0
        self.patrol_count = 0
        self.night_count = 0
        self.post_counts: Dict[int, int] = {}
        self.last_shift_end: Optional[datetime] = None


class AssignmentResult(NamedTuple):
    assigned_count: int
    unassigned_count: int
    unassigned_shifts: List[int]


def compute_role_slots(post, current_assignments, role_map=None):
    """Compute unfilled role slots for a patrol post.

    Returns list of (role_key, count) pairs for roles still needing soldiers.
    Processes most constrained roles first: driver, commander_officer, soldier.
    """
    if not post.role_requirements:
        return []

    if role_map is None:
        role_map = DEFAULT_REQUIREMENT_ROLE_MAP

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
                if soldier_role in role_map.get(req_role, set()):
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


def assign_week(week_start: date, date_from: date = None, date_to: date = None,
                 post_ids: List[int] = None,
                 time_from: time = None, time_to: time = None,
                 mahlaka_id: int = None, algorithm: str = 'default') -> AssignmentResult:
    """Auto-assign soldiers to unassigned shifts, with optional date/post/time filters."""
    if algorithm == 'v3':
        from app.services.assignment_engine_v3 import assign_week_v3
        return assign_week_v3(week_start, date_from=date_from, date_to=date_to,
                              post_ids=post_ids, time_from=time_from, time_to=time_to,
                              mahlaka_id=mahlaka_id)

    if algorithm == 'v2':
        from app.services.assignment_engine_v2 import assign_week_v2
        return assign_week_v2(week_start, date_from=date_from, date_to=date_to,
                              post_ids=post_ids, time_from=time_from, time_to=time_to,
                              mahlaka_id=mahlaka_id)

    week_end = week_start + timedelta(days=7)
    now = datetime.now()

    # Load per-mahlaka scheduling config
    sc = _load_scheduling_config(mahlaka_id)

    # Load dynamic role map from DB (falls back to defaults if no mahlaka)
    if mahlaka_id:
        from app.models.role import get_role_map
        role_map = get_role_map(mahlaka_id)
    else:
        role_map = DEFAULT_REQUIREMENT_ROLE_MAP

    # Apply date filters (date_to is inclusive)
    actual_start = date_from or week_start
    actual_end = (date_to + timedelta(days=1)) if date_to else week_end

    # Load unassigned, unlocked, future shifts — EXCLUDE standby (handled separately)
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

    # Apply time filter (filter by shift start hour)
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

    # Filter to shifts that still need assignments, with role awareness
    shifts_needing_assignment = []
    for shift in shifts:
        current_assignments = ShiftAssignment.query.filter_by(
            shift_id=shift.id, status='assigned'
        ).all()
        current_count = len(current_assignments)

        if shift.shift_type == 'patrol' and shift.post.role_requirements:
            # Role-based slots for patrol posts
            role_slots = compute_role_slots(shift.post, current_assignments, role_map)
            if role_slots:
                shifts_needing_assignment.append((shift, role_slots))
        else:
            # Guard: simple count, any role
            needed = shift.post.soldiers_required - current_count
            if needed > 0:
                shifts_needing_assignment.append((shift, [(None, needed)]))

    # Sort: chronological by start_time within each day.
    # Interleaving patrol and guard allows soldiers to get guard shifts
    # before patrol consumes them (patrol+standby blocks 16h).
    # Patrol's specific role slots (driver, commander) are still filled first
    # within each patrol shift via compute_role_slots priority ordering.
    shifts_needing_assignment.sort(key=lambda x: (
        x[0].date,                        # process each day fully before moving on
        x[0].start_time,                  # chronological — interleave patrol & guard
    ))

    # Note: we do NOT filter is_at_home here. Home leave intervals (added below)
    # handle per-shift blocking — a soldier returning mid-week can be assigned
    # to shifts after their leave ends.
    soldiers = Soldier.query.filter_by(is_active=True, is_available=True).all()

    # Build history (exclude standby from workload counting)
    history = _build_history(soldiers, week_start, sc)

    # Build constraint index
    constraints = SoldierConstraint.query.filter(
        SoldierConstraint.soldier_id.in_([s.id for s in soldiers]),
    ).all()
    blocked = _build_blocked_intervals(constraints, week_start, week_end)

    # Add home leave intervals (future leaves block assignment even if is_at_home is False now)
    _add_home_leave_intervals(blocked, [s.id for s in soldiers], week_start, week_end)

    # Track assignments made during this run
    assigned_intervals: Dict[int, List[tuple]] = {s.id: [] for s in soldiers}
    # Track patrol dates per soldier for same-day penalty
    patrol_dates: Dict[int, List[date]] = {s.id: [] for s in soldiers}

    # --- Track assigned (shift_id, soldier_id) pairs to prevent duplicates ---
    # Needed because inside no_autoflush, DB queries can't see pending session objects
    assigned_pairs: set = set()

    # Pre-load existing assignments (look back 2 days for rest/overlap checks
    # at the week boundary — e.g. Saturday 21:00 shift affects Sunday 01:00)
    lookback_start = actual_start - timedelta(days=2)
    existing_assignments = ShiftAssignment.query.join(Shift).filter(
        Shift.date >= lookback_start,
        Shift.date < week_end,
        ShiftAssignment.status == 'assigned',
    ).all()
    for ea in existing_assignments:
        assigned_pairs.add((ea.shift_id, ea.soldier_id))
        if ea.soldier_id in assigned_intervals:
            assigned_intervals[ea.soldier_id].append(
                (ea.shift.start_time, ea.shift.end_time)
            )
            if ea.shift.shift_type == 'patrol':
                patrol_dates[ea.soldier_id].append(ea.shift.date)

    assigned_count = 0
    unassigned_shifts = []

    for shift, role_slots in shifts_needing_assignment:
        for role_key, count in role_slots:
            # Determine acceptable soldier roles for this slot
            if role_key is not None:
                acceptable_roles = role_map.get(role_key, set())
            else:
                acceptable_roles = None  # any role OK

            for _ in range(count):
                best = _find_best_candidate(
                    shift, soldiers, blocked, history, assigned_intervals,
                    acceptable_roles=acceptable_roles, sc=sc,
                    patrol_dates=patrol_dates,
                )
                if best:
                    # Guard against duplicate (in-memory fast check +
                    # savepoint-based insert for bulletproof protection)
                    if (shift.id, best.id) in assigned_pairs:
                        continue

                    if not _safe_create_assignment(shift.id, best.id):
                        continue  # duplicate in DB — skip

                    assigned_pairs.add((shift.id, best.id))
                    assigned_intervals[best.id].append((shift.start_time, shift.end_time))

                    # If this is a patrol shift, track the date and block standby time too
                    if shift.shift_type == 'patrol':
                        patrol_dates[best.id].append(shift.date)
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
                    if shift.is_night_shift:
                        history[best.id].night_count += 1
                    history[best.id].post_counts[shift.post_id] = history[best.id].post_counts.get(shift.post_id, 0) + 1

                    # Update last_shift_end for rest calculation.
                    # If standby_counts_as_rest, rest is measured from patrol end
                    # (standby time counts as rest). Otherwise from standby end.
                    if shift.shift_type == 'patrol' and not sc.standby_counts_as_rest:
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

    # Mirror patrol assignments to standby shifts
    standby_count = _assign_standby_shifts(actual_start, actual_end, post_ids)
    assigned_count += standby_count

    # Second pass: ensure every shift has at least 1 soldier
    coverage_count = _ensure_minimum_coverage(
        actual_start, actual_end, soldiers, blocked, post_ids
    )
    assigned_count += coverage_count

    # Re-mirror standby after coverage pass may have changed patrol assignments
    if coverage_count > 0:
        db.session.flush()
        _assign_standby_shifts(actual_start, actual_end, post_ids)

    db.session.commit()
    return AssignmentResult(assigned_count, len(unassigned_shifts), unassigned_shifts)


def remove_conflicting_assignments(soldier_id: int, constraint_start: datetime,
                                     constraint_end: datetime,
                                     mahlaka_id: int = None) -> int:
    """Remove a soldier from shifts that overlap with a constraint.

    Called when an 'unavailable' constraint is added. Finds all overlapping
    assignments (future, unlocked) and deletes them (including linked standby).

    Returns removed_count.
    """
    now = datetime.now()

    # Find all assignments for this soldier where the shift overlaps the constraint
    conflicting = ShiftAssignment.query.join(Shift).filter(
        ShiftAssignment.soldier_id == soldier_id,
        ShiftAssignment.status == 'assigned',
        Shift.start_time < constraint_end,
        Shift.end_time > constraint_start,
        Shift.is_locked == False,
        Shift.end_time > now,
    ).all()

    if not conflicting:
        return 0

    removed_count = 0

    with db.session.no_autoflush:
        for assignment in conflicting:
            shift = assignment.shift

            # If this is a patrol shift, also remove from linked standby
            if shift.shift_type == 'patrol':
                standby_shifts = Shift.query.filter(
                    Shift.source_shift_id == shift.id,
                    Shift.shift_type == 'standby',
                ).all()
                for standby in standby_shifts:
                    standby_assignment = ShiftAssignment.query.filter_by(
                        shift_id=standby.id,
                        soldier_id=soldier_id,
                        status='assigned',
                    ).first()
                    if standby_assignment:
                        db.session.delete(standby_assignment)
                        removed_count += 1

            db.session.delete(assignment)
            removed_count += 1

    db.session.flush()

    return removed_count


def _assign_standby_shifts(date_start: date, date_end: date, post_ids: List[int] = None) -> int:
    """Copy assignments from patrol shifts to their linked standby shifts."""
    query = Shift.query.filter(
        Shift.date >= date_start,
        Shift.date < date_end,
        Shift.shift_type == 'standby',
        Shift.is_locked == False,
        Shift.source_shift_id.isnot(None),
    )
    if post_ids:
        query = query.filter(Shift.post_id.in_(post_ids))
    standby_shifts = query.all()

    count = 0
    with db.session.no_autoflush:
        for standby in standby_shifts:
            # Get source patrol assignments
            source_assignments = ShiftAssignment.query.filter_by(
                shift_id=standby.source_shift_id, status='assigned'
            ).all()
            source_soldier_ids = {sa.soldier_id for sa in source_assignments}

            # Get current standby assignments
            existing_assignments = ShiftAssignment.query.filter_by(
                shift_id=standby.id, status='assigned'
            ).all()
            existing_soldier_ids = {ea.soldier_id for ea in existing_assignments}

            # Skip if already in sync
            if source_soldier_ids == existing_soldier_ids:
                continue

            # Clear stale standby assignments and re-copy from patrol
            for ea in existing_assignments:
                db.session.delete(ea)

            # Flush deletes before inserting to avoid duplicate key
            db.session.flush()

            for sa in source_assignments:
                if _safe_create_assignment(standby.id, sa.soldier_id):
                    count += 1

    return count


def _build_history(soldiers: List[Soldier], week_start: date,
                   sc: SchedulingConfig) -> Dict[int, SoldierHistory]:
    """Build shift history for each soldier from the last N days.
    Excludes standby from workload counting but includes standby end times for rest calc.
    Onboarding soldiers get their counts seeded with the team average."""
    cutoff = datetime.combine(week_start - timedelta(days=sc.history_window_days), datetime.min.time())
    now = datetime.now()
    history: Dict[int, SoldierHistory] = {}
    onboarding_ids: List[int] = []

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
                # Track night shifts (start between 22:00-06:00)
                if a.shift.is_night_shift:
                    h.night_count += 1
                # Track per-post counts for diversity
                post_id = a.shift.post_id
                h.post_counts[post_id] = h.post_counts.get(post_id, 0) + 1
            # Track latest end time for rest calculation.
            # If standby_counts_as_rest, skip standby shifts so rest is measured
            # from patrol end (treating standby as rest time).
            if sc.standby_counts_as_rest and a.shift.shift_type == 'standby':
                continue
            if h.last_shift_end is None or a.shift.end_time > h.last_shift_end:
                h.last_shift_end = a.shift.end_time
        history[soldier.id] = h

        if soldier.onboarding_until and soldier.onboarding_until > now:
            onboarding_ids.append(soldier.id)

    # Seed onboarding soldiers with team average counts so they aren't
    # flooded with shifts. Only override workload counts — keep real
    # last_shift_end and post_counts for rest/diversity tracking.
    if onboarding_ids:
        non_onboarding = [h for sid, h in history.items() if sid not in onboarding_ids]
        if non_onboarding:
            n = len(non_onboarding)
            avg_total = sum(h.total_shift_count for h in non_onboarding) / n
            avg_guard = sum(h.guard_count for h in non_onboarding) / n
            avg_patrol = sum(h.patrol_count for h in non_onboarding) / n
            avg_night = sum(h.night_count for h in non_onboarding) / n

            for sid in onboarding_ids:
                h = history[sid]
                # Use the higher of actual count or team average — don't reduce
                # a soldier's score if they somehow already have more shifts
                h.total_shift_count = max(h.total_shift_count, round(avg_total))
                h.guard_count = max(h.guard_count, round(avg_guard))
                h.patrol_count = max(h.patrol_count, round(avg_patrol))
                h.night_count = max(h.night_count, round(avg_night))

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


def _add_home_leave_intervals(
    blocked: Dict[int, List[tuple]],
    soldier_ids: List[int],
    week_start: date,
    week_end: date,
) -> None:
    """Add home leave intervals to the blocked dict.

    Checks SoldierHomeLeave records that overlap with the scheduling window,
    including future leaves for soldiers currently at base.

    Home leave intervals are tagged with 'home_leave' so that _is_blocked
    applies start-time-only logic: a soldier is blocked only if the shift
    STARTS during their leave. If the shift starts before the leave begins,
    the soldier is still available — they won't go home until replaced.
    """
    leaves = SoldierHomeLeave.query.filter(
        SoldierHomeLeave.soldier_id.in_(soldier_ids),
        SoldierHomeLeave.start_time < datetime.combine(week_end, datetime.min.time()),
        SoldierHomeLeave.end_time > datetime.combine(week_start, datetime.min.time()),
    ).all()

    for leave in leaves:
        if leave.soldier_id not in blocked:
            blocked[leave.soldier_id] = []
        blocked[leave.soldier_id].append((leave.start_time, leave.end_time, 'home_leave'))


def _ensure_minimum_coverage(
    week_start: date,
    week_end: date,
    soldiers: List[Soldier],
    blocked: Dict[int, List[tuple]],
    post_ids: List[int] = None,
) -> int:
    """Second pass: ensure every shift has at least 1 soldier assigned.

    After the greedy first pass, some shifts may be empty because:
    - All free soldiers were consumed by earlier overlapping shifts
    - Timing/rest constraints prevented assignment

    Strategy:
    1. Find shifts with 0 assignments
    2. Try to assign a free soldier WITH adequate rest first
    3. Fall back to any free soldier (ignore rest) if no rested candidate
    4. If no free soldier, steal from an overlapping shift that has excess
       (more assigned than required, or at least more than 1)

    Returns number of additional assignments made.
    """
    from app.models.post import ROLE_POST_EXCLUSIONS

    # Load all unfilled shifts (including partially filled)
    empty_shifts = []
    all_shifts = Shift.query.filter(
        Shift.date >= week_start,
        Shift.date < week_end,
        Shift.is_locked == False,
        Shift.shift_type != 'standby',
    )
    if post_ids:
        all_shifts = all_shifts.filter(Shift.post_id.in_(post_ids))
    all_shifts = all_shifts.order_by(Shift.start_time).all()

    for shift in all_shifts:
        asg_count = ShiftAssignment.query.filter_by(
            shift_id=shift.id, status='assigned'
        ).count()
        if asg_count == 0:
            empty_shifts.append(shift)

    if not empty_shifts:
        return 0

    soldier_ids = {s.id for s in soldiers}
    added = 0

    def _coverage_rest_ok(soldier_id, target_shift):
        """Check dynamic rest in both directions for a coverage assignment.

        Returns True if assigning this soldier to target_shift does NOT
        create a rest violation with their adjacent assignments.

        Checks:
        - Previous assignment end → target start (forward rest)
        - Target end → next assignment start (backward rest)

        Uses dynamic rest: required rest = duration of the preceding shift.
        Hard minimum: 50% of required rest.
        """
        shift_duration_h = (
            target_shift.end_time - target_shift.start_time
        ).total_seconds() / 3600

        # Find the closest preceding non-standby assignment
        prev_asg = ShiftAssignment.query.join(Shift).filter(
            ShiftAssignment.soldier_id == soldier_id,
            ShiftAssignment.status == 'assigned',
            Shift.end_time <= target_shift.start_time,
            Shift.shift_type != 'standby',
        ).order_by(Shift.end_time.desc()).first()

        if prev_asg:
            # Check if a standby exists between prev and target (standby = rest)
            standby_between = ShiftAssignment.query.join(Shift).filter(
                ShiftAssignment.soldier_id == soldier_id,
                ShiftAssignment.status == 'assigned',
                Shift.shift_type == 'standby',
                Shift.start_time >= prev_asg.shift.end_time,
                Shift.end_time <= target_shift.start_time,
            ).first()
            if not standby_between:
                prev_duration = (
                    prev_asg.shift.end_time - prev_asg.shift.start_time
                ).total_seconds() / 3600
                gap = (
                    target_shift.start_time - prev_asg.shift.end_time
                ).total_seconds() / 3600
                hard_min = prev_duration * 0.5
                if gap < hard_min:
                    return False

        # Find the closest following non-standby assignment
        next_asg = ShiftAssignment.query.join(Shift).filter(
            ShiftAssignment.soldier_id == soldier_id,
            ShiftAssignment.status == 'assigned',
            Shift.start_time >= target_shift.end_time,
            Shift.shift_type != 'standby',
        ).order_by(Shift.start_time.asc()).first()

        if next_asg:
            # Check if a standby exists between target and next (standby = rest)
            standby_between = ShiftAssignment.query.join(Shift).filter(
                ShiftAssignment.soldier_id == soldier_id,
                ShiftAssignment.status == 'assigned',
                Shift.shift_type == 'standby',
                Shift.start_time >= target_shift.end_time,
                Shift.end_time <= next_asg.shift.start_time,
            ).first()
            if not standby_between:
                gap = (
                    next_asg.shift.start_time - target_shift.end_time
                ).total_seconds() / 3600
                hard_min = shift_duration_h * 0.5
                if gap < hard_min:
                    return False

        return True

    for shift in empty_shifts:
        post_name = shift.post.name if shift.post else ''

        # Strategy 1: Find free soldiers, preferring those with adequate rest.
        # Two tiers: rested candidates first, then any candidate (rest-violating).
        rested_candidates = []   # (workload, soldier)
        any_candidates = []      # (workload, soldier) — includes rest-violating

        for soldier in soldiers:
            # Hard blocks only
            if soldier.restricted_to_post_id is not None:
                if shift.post_id != soldier.restricted_to_post_id:
                    continue
            if soldier.role in ROLE_POST_EXCLUSIONS:
                if ROLE_POST_EXCLUSIONS[soldier.role] in post_name:
                    continue
            if _is_blocked(soldier.id, shift, blocked):
                continue

            # Check overlap with EXISTING assignments
            has_overlap = ShiftAssignment.query.join(Shift).filter(
                ShiftAssignment.soldier_id == soldier.id,
                ShiftAssignment.status == 'assigned',
                Shift.start_time < shift.end_time,
                Shift.end_time > shift.start_time,
            ).first() is not None

            if has_overlap:
                continue

            # Workload for fairness
            workload = ShiftAssignment.query.join(Shift).filter(
                ShiftAssignment.soldier_id == soldier.id,
                ShiftAssignment.status == 'assigned',
                Shift.date >= week_start,
                Shift.date < week_end,
                Shift.shift_type != 'standby',
            ).count()

            any_candidates.append((workload, soldier))

            # Check rest (both directions)
            if _coverage_rest_ok(soldier.id, shift):
                rested_candidates.append((workload, soldier))

        # Prefer rested candidates; fall back to any if none rested
        best = None
        chosen_pool = rested_candidates if rested_candidates else any_candidates
        if chosen_pool:
            chosen_pool.sort(key=lambda x: x[0])
            best = chosen_pool[0][1]

        if best:
            if _safe_create_assignment(shift.id, best.id):
                added += 1
            continue

        # Strategy 2: Steal from an overlapping shift with excess soldiers
        # Find overlapping shifts that have more soldiers than their minimum (1)
        overlapping_shifts = Shift.query.filter(
            Shift.date >= week_start,
            Shift.date < week_end,
            Shift.start_time < shift.end_time,
            Shift.end_time > shift.start_time,
            Shift.id != shift.id,
            Shift.shift_type != 'standby',
        ).all()

        best_steal = None
        best_donor_excess = float('-inf')

        for donor_shift in overlapping_shifts:
            donor_assignments = ShiftAssignment.query.filter_by(
                shift_id=donor_shift.id, status='assigned'
            ).all()
            donor_count = len(donor_assignments)
            donor_needed = donor_shift.post.total_soldiers_required

            # Only steal if donor has more than 1 (keep at least 1 in donor)
            if donor_count <= 1:
                continue

            excess = donor_count - max(donor_needed, 1)

            for da in donor_assignments:
                soldier = da.soldier
                if soldier.id not in soldier_ids:
                    continue
                # Check the soldier can serve at the target shift
                if soldier.restricted_to_post_id is not None:
                    if shift.post_id != soldier.restricted_to_post_id:
                        continue
                if soldier.role in ROLE_POST_EXCLUSIONS:
                    if ROLE_POST_EXCLUSIONS[soldier.role] in post_name:
                        continue
                if _is_blocked(soldier.id, shift, blocked):
                    continue

                # Prefer stealing from shifts with the most excess
                if excess > best_donor_excess or (excess == best_donor_excess and best_steal is None):
                    best_donor_excess = excess
                    best_steal = (da, soldier, donor_shift)

        if best_steal:
            da, soldier, donor_shift = best_steal
            # Remove from donor
            db.session.delete(da)
            # Also remove from linked standby if patrol
            if donor_shift.shift_type == 'patrol':
                standby_shifts = Shift.query.filter(
                    Shift.source_shift_id == donor_shift.id,
                    Shift.shift_type == 'standby',
                ).all()
                for sb in standby_shifts:
                    sb_asg = ShiftAssignment.query.filter_by(
                        shift_id=sb.id, soldier_id=soldier.id, status='assigned'
                    ).first()
                    if sb_asg:
                        db.session.delete(sb_asg)
            # Assign to empty shift
            db.session.flush()  # flush deletes first
            if _safe_create_assignment(shift.id, soldier.id):
                added += 1

    return added


def _is_blocked(soldier_id: int, shift: Shift, blocked: Dict[int, List[tuple]]) -> bool:
    """Check if soldier is blocked during the shift time.

    Two blocking modes based on interval type:
    - Constraints (2-tuple): overlap check — any overlap blocks the soldier.
    - Home leave (3-tuple tagged 'home_leave'): start-time check — soldier is
      blocked only if the shift STARTS during the leave. If the shift starts
      before the leave begins, the soldier is still available (they won't go
      home until their replacement arrives and the shift ends).
    """
    if soldier_id not in blocked:
        return False
    for interval in blocked[soldier_id]:
        if len(interval) == 3 and interval[2] == 'home_leave':
            # Home leave: block only if shift starts during the leave
            start, end, _ = interval
            if start <= shift.start_time < end:
                return True
        else:
            # Constraint: standard overlap check
            start, end = interval[0], interval[1]
            if shift.start_time < end and shift.end_time > start:
                return True
    return False


def _has_overlap(soldier_id: int, shift: Shift, assigned_intervals: Dict[int, List[tuple]]) -> bool:
    """Check if soldier already has an overlapping shift."""
    for start, end in assigned_intervals.get(soldier_id, []):
        if shift.start_time < end and shift.end_time > start:
            return True
    return False


def _had_night_shift_previous_night(soldier_id: int, shift: Shift,
                                     assigned_intervals: Dict[int, List[tuple]]) -> bool:
    """Check if soldier had a night shift the previous night (back-to-back nights blocked)."""
    if not shift.is_night_shift:
        return False

    # Determine which "night" this shift belongs to
    if shift.start_time.hour >= 22:
        this_night = shift.start_time.date()
    else:  # 00:00-05:59
        this_night = shift.start_time.date() - timedelta(days=1)

    prev_night = this_night - timedelta(days=1)

    # Check if any assigned interval is a night shift on the previous night
    for start, end in assigned_intervals.get(soldier_id, []):
        if start.hour >= 22 or start.hour < 6:
            interval_night = start.date() if start.hour >= 22 else start.date() - timedelta(days=1)
            if interval_night == prev_night:
                return True

    return False


def _has_enough_rest(soldier_id: int, shift: Shift, history: Dict[int, SoldierHistory],
                     assigned_intervals: Dict[int, List[tuple]],
                     sc: SchedulingConfig) -> bool:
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
    return hours_rest >= sc.minimum_rest_hours


def _compute_score(soldier: Soldier, shift: Shift, history_entry: SoldierHistory,
                   post_id: int, sc: SchedulingConfig,
                   patrol_dates: Dict[int, List[date]] = None) -> float:
    """Compute assignment score. Lower = better candidate.

    Priority: post diversity > rest > fairness (total shifts).
    """
    score = 0.0

    # Fairness: penalize soldiers with more total shifts (equality)
    score += history_entry.total_shift_count * sc.weight_total_shifts

    # Type balance: spread guard/patrol evenly per soldier
    if shift.shift_type == 'guard':
        score += history_entry.guard_count * sc.weight_type_shifts
    else:
        score += history_entry.patrol_count * sc.weight_type_shifts

    # Night balance: penalize soldiers who already have more night shifts
    if shift.is_night_shift:
        score += history_entry.night_count * sc.weight_night_shifts

    # Same-day penalty: discourage assigning a soldier to multiple patrols on the same day
    if patrol_dates and shift.shift_type == 'patrol':
        same_day_count = patrol_dates.get(soldier.id, []).count(shift.date)
        score += same_day_count * sc.weight_same_day_penalty

    same_post_count = history_entry.post_counts.get(post_id, 0)

    if soldier.restricted_to_post_id is not None:
        # Soldiers restricted to a specific post: exempt from post diversity
        # penalties since they can't diversify. Give them priority at their post.
        score -= sc.weight_restricted_role
    else:
        # Post diversity: penalize repeating the same post (linear)
        score += same_post_count * sc.weight_post_repeat

        # Post concentration: harsh penalty for high % of shifts at the same post
        if history_entry.total_shift_count > 0:
            concentration = same_post_count / history_entry.total_shift_count
            score += (concentration ** 2) * same_post_count * sc.weight_post_concentration

    if history_entry.last_shift_end and history_entry.last_shift_end < shift.start_time:
        hours_rest = (shift.start_time - history_entry.last_shift_end).total_seconds() / 3600
        score -= min(hours_rest, 48) * sc.weight_rest_per_hour

    score += random.uniform(0, sc.tiebreaker_max)
    return score


def _find_best_candidate(
    shift: Shift,
    soldiers: List[Soldier],
    blocked: Dict[int, List[tuple]],
    history: Dict[int, SoldierHistory],
    assigned_intervals: Dict[int, List[tuple]],
    acceptable_roles: Optional[Set[str]] = None,
    sc: SchedulingConfig = None,
    patrol_dates: Dict[int, List[date]] = None,
) -> Optional[Soldier]:
    """Find the best soldier for a shift based on scoring and optional role filter.

    Two-pass approach: first try soldiers with enough rest, then fall back to
    tired soldiers if no rested candidate exists — every post must be manned.
    """
    if sc is None:
        sc = SchedulingConfig()

    rested_candidates = []
    tired_candidates = []
    consecutive_night_candidates = []

    post_name = shift.post.name if shift.post else ''

    for soldier in soldiers:
        # Role filter
        if acceptable_roles is not None and soldier.role not in acceptable_roles:
            continue
        # Per-soldier post restriction: soldier can only serve at a specific post
        if soldier.restricted_to_post_id is not None:
            if shift.post_id != soldier.restricted_to_post_id:
                continue
        # Post exclusion: some roles cannot serve at specific posts
        if soldier.role in ROLE_POST_EXCLUSIONS:
            excluded_post = ROLE_POST_EXCLUSIONS[soldier.role]
            if excluded_post in post_name:
                continue
        if _is_blocked(soldier.id, shift, blocked):
            continue
        if _has_overlap(soldier.id, shift, assigned_intervals):
            continue

        score = _compute_score(soldier, shift, history[soldier.id], shift.post_id, sc, patrol_dates)

        if _had_night_shift_previous_night(soldier.id, shift, assigned_intervals):
            # Consecutive nights: last resort, heavy penalty
            consecutive_night_candidates.append((soldier, score + sc.weight_tired_penalty * 2))
        elif _has_enough_rest(soldier.id, shift, history, assigned_intervals, sc):
            rested_candidates.append((soldier, score))
        elif soldier.restricted_to_post_id == shift.post_id:
            # Restricted soldiers compete in the rested pool even when tired,
            # since they have no other post to serve at. Tired penalty still applies.
            rested_candidates.append((soldier, score + sc.weight_tired_penalty))
        else:
            # Tired soldiers get a penalty but are still considered
            tired_candidates.append((soldier, score + sc.weight_tired_penalty))

    # Three-tier fallback: rested → tired → consecutive night
    if rested_candidates:
        candidates = rested_candidates
    elif tired_candidates:
        candidates = tired_candidates
    else:
        candidates = consecutive_night_candidates

    if not candidates:
        return None

    candidates.sort(key=lambda x: x[1])
    return candidates[0][0]
