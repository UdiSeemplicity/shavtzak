import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import List, Dict, Optional, NamedTuple, Set
from app.extensions import db
from app.models.soldier import Soldier, SoldierConstraint
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.post import REQUIREMENT_ROLE_MAP as DEFAULT_REQUIREMENT_ROLE_MAP, ROLE_POST_EXCLUSIONS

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
WEIGHT_RESTRICTED_ROLE = 30.0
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
    weight_restricted_role: float = 30.0
    weight_night_shifts: float = 8.0
    weight_tired_penalty: float = 50.0
    tiebreaker_max: float = 0.5
    standby_counts_as_rest: bool = False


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
                 mahlaka_id: int = None) -> AssignmentResult:
    """Auto-assign soldiers to unassigned shifts, with optional date/post/time filters."""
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

    # Find the כוננות post to exclude from main loop — its shifts are
    # mirrored from patrol by _assign_standby_shifts(), never independently assigned.
    # (Old כוננות shifts may still have shift_type='guard', so we exclude by post_id)
    from app.models.post import Post
    standby_post = Post.query.filter(
        Post.is_active == True,
        Post.name.contains('כוננות'),
    ).first()
    standby_post_id = standby_post.id if standby_post else None

    # Load unassigned, unlocked shifts.
    # Exclude standby shifts AND the כוננות post entirely — mirrored later.
    # Skip shifts that have already ended (in the past)
    query = Shift.query.filter(
        Shift.date >= actual_start,
        Shift.date < actual_end,
        Shift.is_locked == False,
        Shift.shift_type != 'standby',
        Shift.end_time > now,
    )
    if standby_post_id:
        query = query.filter(Shift.post_id != standby_post_id)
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

    soldiers = Soldier.query.filter_by(is_active=True, is_available=True, is_at_home=False).all()

    # Build history (exclude standby from workload counting)
    history = _build_history(soldiers, week_start, sc)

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

    # Compute average shift count for catch-up capping
    if history:
        avg_total_shifts = sum(h.total_shift_count for h in history.values()) / len(history)
    else:
        avg_total_shifts = 0.0

    # Load imbalance threshold from DB config
    from app.models.mahlaka_config import get_config as _get_cfg
    _imbalance_threshold = 3
    if mahlaka_id:
        _cfg = _get_cfg(mahlaka_id)
        _imbalance_threshold = _cfg.imbalance_threshold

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
                    avg_total_shifts=avg_total_shifts,
                    imbalance_threshold=_imbalance_threshold,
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

    # Flush so patrol assignments are visible to standby mirroring query
    db.session.flush()

    # Mirror patrol assignments to standby shifts (always — regardless of post_ids)
    standby_count = _assign_standby_shifts(actual_start, actual_end)
    assigned_count += standby_count

    db.session.commit()
    return AssignmentResult(assigned_count, len(unassigned_shifts), unassigned_shifts)


def remove_conflicting_assignments(soldier_id: int, constraint_start: datetime,
                                     constraint_end: datetime,
                                     mahlaka_id: int = None) -> tuple:
    """Remove a soldier from shifts that overlap with a constraint, then re-assign.

    Called when an 'unavailable' constraint is added. Finds all overlapping
    assignments (future, unlocked), deletes them (including linked standby),
    and re-runs the assignment engine to fill the empty slots.

    Returns (removed_count, reassigned_count).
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
        return (0, 0)

    removed_count = 0
    affected_week_starts = set()

    for assignment in conflicting:
        shift = assignment.shift

        # Track the week this shift belongs to (Monday of that week)
        week_start = shift.date - timedelta(days=shift.date.weekday())
        affected_week_starts.add(week_start)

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

    # Re-assign for each affected week
    reassigned_count = 0
    for ws in sorted(affected_week_starts):
        result = assign_week(ws, mahlaka_id=mahlaka_id)
        reassigned_count += result.assigned_count

    return (removed_count, reassigned_count)


def _assign_standby_shifts(date_start: date, date_end: date) -> int:
    """Copy assignments from patrol shifts to their linked standby shifts.

    Each כוננות shift gets the same soldiers as the patrol that ended
    when the כוננות starts. For orphan standby shifts (missing source_shift_id),
    finds the matching patrol by time and links them first.
    Also converts old 'guard'-type כוננות shifts to 'standby'.

    Uses start_time (not date) for range checks with a 1-day buffer,
    because shifts at day boundaries (e.g., 06:00) may have a date
    that falls outside the week even though they belong to it.
    """
    from app.models.post import Post

    # Use start_time range with 1-day buffer to catch boundary shifts
    range_start = datetime.combine(date_start, datetime.min.time())
    range_end = datetime.combine(date_end + timedelta(days=1), datetime.min.time())

    # Fix old כוננות shifts that have shift_type='guard' instead of 'standby'
    standby_post = Post.query.filter(
        Post.is_active == True,
        Post.name.contains('כוננות'),
    ).first()
    if standby_post:
        old_guard_shifts = Shift.query.filter(
            Shift.post_id == standby_post.id,
            Shift.start_time >= range_start,
            Shift.start_time < range_end,
            Shift.shift_type == 'guard',
        ).all()
        for s in old_guard_shifts:
            s.shift_type = 'standby'
        if old_guard_shifts:
            db.session.flush()

    # Get ALL standby shifts in the range (linked + orphans)
    # Use start_time with buffer instead of date to catch boundary shifts
    standby_shifts = Shift.query.filter(
        Shift.start_time >= range_start,
        Shift.start_time < range_end,
        Shift.shift_type == 'standby',
        Shift.is_locked == False,
    ).all()

    # Link orphan standby shifts to their patrol by time matching
    for standby in standby_shifts:
        if standby.source_shift_id is None:
            # Find the patrol shift that ended when this standby starts
            patrol = Shift.query.filter(
                Shift.shift_type == 'patrol',
                Shift.end_time == standby.start_time,
            ).first()
            if patrol:
                standby.source_shift_id = patrol.id
    db.session.flush()

    count = 0
    for standby in standby_shifts:
        if standby.source_shift_id is None:
            continue  # No matching patrol found — skip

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

        # Differential sync: only remove/add what changed
        # (delete-all then re-add causes MySQL duplicate key errors)
        to_remove = existing_soldier_ids - source_soldier_ids
        to_add = source_soldier_ids - existing_soldier_ids

        # Remove soldiers no longer in patrol
        for ea in existing_assignments:
            if ea.soldier_id in to_remove:
                db.session.delete(ea)

        # Flush deletes before inserts to avoid unique constraint violation
        if to_remove:
            db.session.flush()

        # Add soldiers from patrol that aren't on standby yet
        for soldier_id in to_add:
            assignment = ShiftAssignment(
                shift_id=standby.id,
                soldier_id=soldier_id,
                assigned_by='auto',
            )
            db.session.add(assignment)
            count += 1

    return count


def _build_history(soldiers: List[Soldier], week_start: date,
                   sc: SchedulingConfig) -> Dict[int, SoldierHistory]:
    """Build shift history for each soldier from the last N days.
    Excludes standby from workload counting but includes standby end times for rest calc."""
    cutoff = datetime.combine(week_start - timedelta(days=sc.history_window_days), datetime.min.time())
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
                   avg_total_shifts: float = 0.0,
                   imbalance_threshold: int = 3) -> float:
    """Compute assignment score. Lower = better candidate.

    Priority: post diversity > rest > fairness (total shifts).

    Soldiers returning from home (0 shifts) get a capped advantage:
    their effective count is at most `imbalance_threshold` below the
    group average, so they catch up gradually instead of being assigned
    to every shift at once.
    """
    score = 0.0

    # Cap the catch-up advantage: soldiers can't benefit from being more than
    # imbalance_threshold shifts below the average
    floor = max(0, avg_total_shifts - imbalance_threshold)
    effective_total = max(history_entry.total_shift_count, floor)
    effective_guard = max(history_entry.guard_count, floor / 2) if history_entry.total_shift_count == 0 else history_entry.guard_count
    effective_patrol = max(history_entry.patrol_count, floor / 2) if history_entry.total_shift_count == 0 else history_entry.patrol_count
    effective_night = max(history_entry.night_count, floor / 3) if history_entry.total_shift_count == 0 else history_entry.night_count

    # Fairness: penalize soldiers with more total shifts (equality)
    score += effective_total * sc.weight_total_shifts

    # Type balance: spread guard/patrol evenly per soldier
    if shift.shift_type == 'guard':
        score += effective_guard * sc.weight_type_shifts
    else:
        score += effective_patrol * sc.weight_type_shifts

    # Night balance: penalize soldiers who already have more night shifts
    if shift.is_night_shift:
        score += effective_night * sc.weight_night_shifts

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
    avg_total_shifts: float = 0.0,
    imbalance_threshold: int = 3,
) -> Optional[Soldier]:
    """Find the best soldier for a shift based on scoring and optional role filter.

    Two-pass approach: first try soldiers with enough rest, then fall back to
    tired soldiers if no rested candidate exists — every post must be manned.
    """
    if sc is None:
        sc = SchedulingConfig()

    rested_candidates = []
    tired_candidates = []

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

        score = _compute_score(soldier, shift, history[soldier.id], shift.post_id, sc,
                               avg_total_shifts=avg_total_shifts,
                               imbalance_threshold=imbalance_threshold)

        if _has_enough_rest(soldier.id, shift, history, assigned_intervals, sc):
            rested_candidates.append((soldier, score))
        else:
            # Tired soldiers get a penalty but are still considered
            tired_candidates.append((soldier, score + sc.weight_tired_penalty))

    # Prefer rested soldiers; fall back to tired ones if none available
    candidates = rested_candidates if rested_candidates else tired_candidates

    if not candidates:
        return None

    candidates.sort(key=lambda x: x[1])
    return candidates[0][0]
