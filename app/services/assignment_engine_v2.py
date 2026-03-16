"""
Assignment Engine V2 — built one constraint at a time.
All parameters are configurable per-mahlaka via MahlakaConfig.

Rule 1: Basic assignment with overlap prevention.
Rule 2: Dynamic rest — rest ≥ previous shift duration. Standby = rest.
Rule 3: Post exclusions by role (configurable per post via excluded_roles).
Rule 4: Short-window fairness (shift count + hours mix, random tiebreaker).
Rule 5: Soldier constraints (unavailability).
Rule 6: Driver reservation (can be toggled on/off).
Rule 7: Standby counts as rest (always — standby IS rest).
Rule 8: Minimum coverage second pass (can be toggled on/off).
Rule 9: Back-to-back night shift avoidance (configurable night hours).
Rule 10: Restricted-soldier spacing — deprioritize if last shift ended < 8h ago
          or already did 2+ shifts today → spreads shifts apart for better rest.
"""

import random
from datetime import date, time, timedelta, datetime
from typing import List, Dict, Optional, Set, Tuple

from app.extensions import db
from app.models.soldier import Soldier, SoldierConstraint
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.mahlaka_config import get_config
from app.services.assignment_engine import (
    AssignmentResult, compute_role_slots, _assign_standby_shifts,
    _get_standby_for_patrol, _build_blocked_intervals, _is_blocked,
    _add_home_leave_intervals, _ensure_minimum_coverage,
    _safe_create_assignment, DEFAULT_REQUIREMENT_ROLE_MAP,
)

# Fallback defaults when no mahlaka config is available
_DEFAULT_NIGHT_START = 23
_DEFAULT_NIGHT_END = 5


def _is_night_hour(hour: int, night_start: int, night_end: int) -> bool:
    """Check if an hour falls within night hours (configurable).
    Handles wrap-around: e.g. night_start=23, night_end=5 means 23:00-04:59."""
    if night_start > night_end:
        # Wraps midnight: e.g. 23-5 means hour >= 23 OR hour < 5
        return hour >= night_start or hour < night_end
    else:
        # Same-day range (unusual but supported): e.g. 0-6
        return night_start <= hour < night_end


def _night_date_for(start_time: datetime, night_start: int) -> date:
    """Normalize a night shift's start time to a 'night date'.
    A shift starting at 23:00 on Monday belongs to Monday night.
    A shift starting at 02:00 on Tuesday also belongs to Monday night."""
    if start_time.hour >= night_start:
        return start_time.date()
    else:
        return start_time.date() - timedelta(days=1)


def _had_previous_night(soldier_id: int, shift: Shift,
                        night_dates: Dict[int, Set[date]],
                        night_start: int, night_end: int) -> bool:
    """Check if soldier had a night shift the previous night.
    Only relevant when the current shift is also a night shift."""
    if not _is_night_hour(shift.start_time.hour, night_start, night_end):
        return False
    this_night = _night_date_for(shift.start_time, night_start)
    prev_night = this_night - timedelta(days=1)
    return prev_night in night_dates.get(soldier_id, set())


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


def _get_required_rest(soldier_id: int,
                       last_shift_duration: Dict[int, Optional[float]]) -> float:
    """Dynamic rest: soldier needs rest ≥ duration of their previous shift.
    Returns 0 if no prior shift (fully rested) or last shift was standby (= rest)."""
    duration = last_shift_duration.get(soldier_id)
    if duration is None:
        return 0  # no prior shift or last was standby — no rest needed
    return duration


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

    # --- Load configurable parameters ---
    cfg = get_config(mahlaka_id) if mahlaka_id else None
    fairness_days = cfg.fairness_window_days if cfg else 2
    tiebreaker_max = cfg.tiebreaker_max if cfg else 0.5
    driver_reservation_on = cfg.enable_driver_reservation if cfg else True
    coverage_pass_on = cfg.enable_minimum_coverage if cfg else True
    night_start = cfg.night_start_hour if cfg else _DEFAULT_NIGHT_START
    night_end = cfg.night_end_hour if cfg else _DEFAULT_NIGHT_END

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

    # Sort: chronologically, but patrol before guard at the same time.
    # Patrols have strict role requirements and are harder to fill, so they
    # get first pick of soldiers before guards consume them.
    type_priority = {'patrol': 0, 'guard': 1}
    shifts_needing_assignment.sort(
        key=lambda x: (x[0].date, x[0].start_time,
                       type_priority.get(x[0].shift_type, 2))
    )

    # --- Load available soldiers ---
    # Note: we do NOT filter is_at_home here. Home leave intervals (added below)
    # handle per-shift blocking — a soldier returning mid-week can be assigned
    # to shifts after their leave ends.
    soldiers = Soldier.query.filter_by(is_active=True, is_available=True).all()

    # --- Rule 5: Build blocked intervals from soldier constraints ---
    constraints = SoldierConstraint.query.filter(
        SoldierConstraint.soldier_id.in_([s.id for s in soldiers]),
    ).all()
    blocked = _build_blocked_intervals(constraints, week_start, week_end)

    # Add home leave intervals (future leaves block assignment even if is_at_home is False now)
    _add_home_leave_intervals(blocked, [s.id for s in soldiers], week_start, week_end)

    # --- Track intervals for overlap detection ---
    assigned_intervals: Dict[int, List[tuple]] = {s.id: [] for s in soldiers}

    # --- Track last shift end for rest calculation ---
    # Standby is always rest — skip standby when tracking rest.
    last_shift_end: Dict[int, Optional[datetime]] = {s.id: None for s in soldiers}

    # --- Track last shift duration for dynamic rest ---
    # Rest required ≥ previous shift duration. None = no prior shift or last was standby.
    last_shift_duration: Dict[int, Optional[float]] = {s.id: None for s in soldiers}

    # --- Rule 4: Track recent shift counts and hours per soldier ---
    # Lists per soldier — we count shifts + hours within a rolling window.
    # Standby excluded from counts.
    recent_shift_dates: Dict[int, List[date]] = {s.id: [] for s in soldiers}
    recent_shift_hours: Dict[int, List[Tuple[date, float]]] = {s.id: [] for s in soldiers}

    # --- Rule 9: Track which calendar nights each soldier has been assigned ---
    night_dates: Dict[int, Set[date]] = {s.id: set() for s in soldiers}

    # --- Track daily shift count per soldier (for clustering restricted soldiers) ---
    # After 2 non-standby shifts in one day, restricted soldiers lose priority
    # so others get a chance — gives restricted soldiers contiguous rest blocks.
    daily_shift_count: Dict[int, Dict[date, int]] = {s.id: {} for s in soldiers}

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
    # Sort existing assignments by time so last_shift_end/duration reflect the latest
    existing_assignments.sort(key=lambda ea: ea.shift.end_time)
    for ea in existing_assignments:
        assigned_pairs.add((ea.shift_id, ea.soldier_id))
        if ea.soldier_id in assigned_intervals:
            assigned_intervals[ea.soldier_id].append(
                (ea.shift.start_time, ea.shift.end_time)
            )
            # Track rest: standby is always rest — skip it for rest tracking.
            is_standby = ea.shift.shift_type == 'standby'
            if not is_standby:
                shift_end = ea.shift.end_time
                current = last_shift_end[ea.soldier_id]
                if current is None or shift_end > current:
                    last_shift_end[ea.soldier_id] = shift_end
                    # Track duration for dynamic rest
                    duration = (ea.shift.end_time - ea.shift.start_time).total_seconds() / 3600
                    last_shift_duration[ea.soldier_id] = duration
            else:
                # Standby is rest — clear the required rest for this soldier
                if ea.soldier_id in last_shift_duration:
                    current_end = last_shift_end.get(ea.soldier_id)
                    if current_end is None or ea.shift.end_time > current_end:
                        last_shift_duration[ea.soldier_id] = None
            # Track daily shift count (non-standby only)
            if not is_standby and ea.soldier_id in daily_shift_count:
                ea_date = ea.shift.date
                daily_shift_count[ea.soldier_id][ea_date] = (
                    daily_shift_count[ea.soldier_id].get(ea_date, 0) + 1
                )
            # Track recent dates + hours (non-standby only)
            if not is_standby and ea.soldier_id in recent_shift_dates:
                recent_shift_dates[ea.soldier_id].append(ea.shift.date)
                duration = (ea.shift.end_time - ea.shift.start_time).total_seconds() / 3600
                recent_shift_hours[ea.soldier_id].append((ea.shift.date, duration))
            # Rule 9: Track night dates
            if (ea.soldier_id in night_dates
                    and not is_standby
                    and _is_night_hour(ea.shift.start_time.hour, night_start, night_end)):
                night_dates[ea.soldier_id].add(
                    _night_date_for(ea.shift.start_time, night_start)
                )

    # --- Rule 6: Track unfilled driver slot intervals and available drivers ---
    driver_roles = role_map.get('driver', set())
    unfilled_driver_intervals: List[Tuple[datetime, datetime]] = []
    for s, role_slots in shifts_needing_assignment:
        for rk, cnt in role_slots:
            if rk == 'driver':
                for _ in range(cnt):
                    unfilled_driver_intervals.append((s.start_time, s.end_time))

    # --- Assignment loop ---
    assigned_count = 0
    unassigned_shifts = []

    for shift, role_slots in shifts_needing_assignment:
        # Hard cap: re-check current count before processing
        max_capacity = shift.post.total_soldiers_required if shift.post else 1
        current = ShiftAssignment.query.filter_by(
            shift_id=shift.id, status='assigned'
        ).count()
        if current >= max_capacity:
            continue

        for role_key, count in role_slots:
            # Determine acceptable roles for this slot
            if role_key is not None:
                acceptable_roles = role_map.get(role_key, set())
            else:
                acceptable_roles = None  # any role

            for _ in range(count):
                # Re-check capacity each iteration to prevent overfill
                current_now = ShiftAssignment.query.filter_by(
                    shift_id=shift.id, status='assigned'
                ).count()
                if current_now >= max_capacity:
                    break

                # Rule 6: Pre-compute whether drivers are free for
                # non-driver duty at this shift's time.  We count how
                # many unfilled driver slots overlap with this shift
                # and how many drivers are currently available.
                _drivers_free_for_guard = False
                if driver_reservation_on and role_key != 'driver':
                    concurrent_need = sum(
                        1 for ds, de in unfilled_driver_intervals
                        if shift.start_time < de and shift.end_time > ds
                    )
                    if concurrent_need == 0:
                        _drivers_free_for_guard = True
                    else:
                        avail_drivers = sum(
                            1 for s2 in soldiers
                            if s2.role in driver_roles
                            and not any(
                                shift.start_time < end and shift.end_time > start
                                for start, end in assigned_intervals.get(s2.id, [])
                            )
                        )
                        _drivers_free_for_guard = avail_drivers > concurrent_need

                def _find_candidates(roles_filter, skip_driver_reservation=False):
                    """Find rested, fallback, and consecutive-night candidates."""
                    rested = []
                    fallback = []
                    consecutive_night = []
                    for soldier in soldiers:
                        # Role filter
                        if roles_filter is not None and soldier.role not in roles_filter:
                            continue
                        # Per-soldier post restriction
                        if soldier.restricted_to_post_id is not None:
                            if shift.post_id != soldier.restricted_to_post_id:
                                continue
                        # Rule 6: Reserve drivers for concurrent driver
                        # slots.  If there are more free drivers than
                        # concurrent need, surplus drivers can do guard.
                        if (driver_reservation_on
                                and not skip_driver_reservation
                                and not _drivers_free_for_guard
                                and role_key != 'driver'
                                and soldier.role in driver_roles):
                            continue
                        # Rule 3: Post exclusion by role (per-post configuration)
                        if shift.post and soldier.role in shift.post.excluded_roles:
                            continue
                        # Rule 5: Soldier constraint (unavailability)
                        if _is_blocked(soldier.id, shift, blocked):
                            continue
                        # Rule 1: Overlap check
                        if _has_overlap(soldier.id, shift, assigned_intervals):
                            continue
                        # Rule 9: Back-to-back night check
                        had_prev_night = _had_previous_night(
                            soldier.id, shift, night_dates, night_start, night_end)
                        # Rule 2: Dynamic rest — rest ≥ previous shift duration
                        rest = _get_rest_hours(soldier.id, shift, last_shift_end)
                        required_rest = _get_required_rest(soldier.id, last_shift_duration)
                        if rest is not None and required_rest > 0:
                            # Hard minimum: at least half the required rest
                            hard_min = required_rest * 0.5
                            if rest < hard_min:
                                continue
                            elif rest < required_rest:
                                if had_prev_night:
                                    consecutive_night.append(soldier)
                                else:
                                    fallback.append(soldier)
                                continue
                        if had_prev_night:
                            consecutive_night.append(soldier)
                        else:
                            rested.append(soldier)
                    return rested, fallback, consecutive_night

                rested_candidates, fallback_candidates, consec_candidates = _find_candidates(acceptable_roles)

                # If no candidates found and this is a typed patrol slot,
                # retry with drivers included — a driver can fill a soldier
                # slot when no actual soldiers are available.
                # skip_driver_reservation=True bypasses Rule 6 so drivers
                # aren't blocked by the reservation check.
                if (not rested_candidates and not fallback_candidates
                        and not consec_candidates
                        and acceptable_roles is not None
                        and role_key != 'driver'):
                    expanded_roles = acceptable_roles | driver_roles
                    rested_candidates, fallback_candidates, consec_candidates = _find_candidates(
                        expanded_roles, skip_driver_reservation=True
                    )

                # Rule 4: Pick candidate with lightest workload in recent window.
                # Uses a mix of shift count + hours. Random tiebreaker for fairness.
                # Soldiers restricted to this post get priority (they have no alternative).
                shift_day = shift.date
                window_days = {shift_day - timedelta(days=i) for i in range(fairness_days)}

                def _fairness_score(soldier_id):
                    """Combined fairness: shift count + total hours.
                    Lower = lighter workload = should be picked first."""
                    count = sum(1 for d in recent_shift_dates.get(soldier_id, [])
                                if d in window_days)
                    hours = sum(h for d, h in recent_shift_hours.get(soldier_id, [])
                                if d in window_days)
                    # Mix: each shift counts as 1, each hour counts as 0.5
                    # This means a 4h guard shift = 1 + 2 = 3, an 8h patrol = 1 + 4 = 5
                    return count + hours * 0.5

                def _sort_key(s):
                    # 0 = restricted to this post (priority), 1 = unrestricted
                    restricted_priority = 0 if s.restricted_to_post_id == shift.post_id else 1
                    # Clustering: if the restricted soldier already has a
                    # shift today and it ended recently (< 8h gap), lose
                    # priority so others take this slot — spreads the 2
                    # daily shifts apart for better rest.  Once the gap
                    # grows to 8h+ they regain priority for their 2nd shift.
                    # No hard cap — if no one else is available they still
                    # get the shift.
                    if restricted_priority == 0:
                        today = daily_shift_count.get(s.id, {}).get(
                            shift.date, 0)
                        if today >= 2:
                            # Already did 2 today — deprioritize for 3rd+
                            restricted_priority = 1
                        elif today == 1:
                            # Had 1 shift today — check gap from last end
                            prev_end = last_shift_end.get(s.id)
                            if prev_end is not None:
                                gap_h = (shift.start_time - prev_end
                                         ).total_seconds() / 3600
                                if gap_h < 8:
                                    # Too soon — let others take this slot
                                    restricted_priority = 1
                    return (restricted_priority, _fairness_score(s.id),
                            random.random() * tiebreaker_max)

                # Three-tier fallback: rested → fallback → consecutive-night
                # Sort: restricted soldiers first, then fewest recent shifts
                best = None
                if rested_candidates:
                    rested_candidates.sort(key=_sort_key)
                    best = rested_candidates[0]
                elif fallback_candidates:
                    fallback_candidates.sort(key=_sort_key)
                    best = fallback_candidates[0]
                elif consec_candidates:
                    consec_candidates.sort(key=_sort_key)
                    best = consec_candidates[0]

                if best:
                    # In-memory fast check + savepoint insert for bulletproof dedup
                    if (shift.id, best.id) in assigned_pairs:
                        continue

                    if not _safe_create_assignment(shift.id, best.id):
                        continue  # duplicate in DB — skip

                    assigned_pairs.add((shift.id, best.id))
                    assigned_intervals[best.id].append((shift.start_time, shift.end_time))

                    # Update last_shift_end and duration for dynamic rest tracking
                    last_shift_end[best.id] = shift.end_time
                    shift_hours = (shift.end_time - shift.start_time).total_seconds() / 3600
                    last_shift_duration[best.id] = shift_hours

                    # Rule 4: track this assignment's date and hours
                    recent_shift_dates[best.id].append(shift.date)
                    recent_shift_hours[best.id].append((shift.date, shift_hours))

                    # Clustering: track daily shift count
                    daily_shift_count[best.id][shift.date] = (
                        daily_shift_count[best.id].get(shift.date, 0) + 1
                    )

                    # Rule 9: track night date
                    if _is_night_hour(shift.start_time.hour, night_start, night_end):
                        night_dates[best.id].add(
                            _night_date_for(shift.start_time, night_start))

                    # Rule 6: remove filled driver slot from unfilled list
                    if role_key == 'driver':
                        for _i, (_ds, _de) in enumerate(unfilled_driver_intervals):
                            if _ds == shift.start_time and _de == shift.end_time:
                                unfilled_driver_intervals.pop(_i)
                                break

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
    standby_count = _assign_standby_shifts(actual_start, actual_end, post_ids)
    assigned_count += standby_count

    # Second pass: ensure every shift has at least 1 soldier (configurable)
    coverage_count = 0
    if coverage_pass_on:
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
