from flask import jsonify, request
from flask_login import current_user
from app.blueprints.api import api_bp
from app.auth_utils import admin_required
from app.extensions import db
from app.models.soldier import Soldier, SoldierConstraint, SoldierHomeLeave, refresh_is_at_home, batch_refresh_at_home
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.post import REQUIREMENT_ROLE_LABELS, ROLE_LABELS
from app.models.role import get_role_labels, get_role_map
from app.services.assignment_engine import (
    compute_role_slots, remove_conflicting_assignments,
    _build_blocked_intervals, _add_home_leave_intervals, _is_blocked,
)
from app.services.assignment_engine_v2 import (
    _has_overlap, _get_rest_hours, _get_required_rest,
)
from app.models.mahlaka_config import get_config
from app.services.audit import log_action
from datetime import datetime, timedelta, date as date_type, time as time_type


@api_bp.before_request
def require_login():
    if not current_user.is_authenticated:
        return jsonify({'error': 'יש להתחבר'}), 401


@api_bp.route('/soldiers')
def list_soldiers():
    soldiers = Soldier.query.filter_by(is_active=True).order_by(Soldier.last_name).all()
    return jsonify([{
        'id': s.id,
        'full_name': s.full_name,
        'role': s.role,
        'is_available': s.is_available,
        'is_at_home': s.is_at_home,
    } for s in soldiers])


@api_bp.route('/soldiers/<int:soldier_id>/availability', methods=['PATCH'])
@admin_required
def toggle_availability(soldier_id):
    soldier = Soldier.query.get_or_404(soldier_id)
    soldier.is_available = not soldier.is_available
    status = 'זמין' if soldier.is_available else 'לא זמין'
    log_action('soldier.availability', 'soldier', soldier.id,
               f'{soldier.full_name}: {status}')
    db.session.commit()
    return jsonify({'id': soldier.id, 'is_available': soldier.is_available})


@api_bp.route('/soldiers/<int:soldier_id>/at-home', methods=['PATCH'])
@admin_required
def toggle_at_home(soldier_id):
    soldier = Soldier.query.get_or_404(soldier_id)
    now = datetime.now()

    if soldier.is_at_home:
        # Returning to base: end all active leaves (set end_time to now)
        active_leaves = SoldierHomeLeave.query.filter(
            SoldierHomeLeave.soldier_id == soldier.id,
            SoldierHomeLeave.start_time <= now,
            SoldierHomeLeave.end_time >= now,
        ).all()
        for leave in active_leaves:
            if leave.start_time >= now:
                # Leave hasn't started yet — delete it
                db.session.delete(leave)
            else:
                leave.end_time = now
        soldier.is_at_home = False
    else:
        # Going home: create a leave starting now with default 7 days
        leave = SoldierHomeLeave(
            soldier_id=soldier.id,
            start_time=now,
            end_time=now + timedelta(days=7),
        )
        db.session.add(leave)
        soldier.is_at_home = True

    status = 'בבית' if soldier.is_at_home else 'בבסיס'
    log_action('soldier.at_home', 'soldier', soldier.id,
               f'{soldier.full_name}: {status}')
    db.session.commit()
    return jsonify({'id': soldier.id, 'is_at_home': soldier.is_at_home})


@api_bp.route('/shifts/<int:shift_id>/available-soldiers')
def available_soldiers(shift_id):
    shift = Shift.query.get_or_404(shift_id)
    assigned_ids = {a.soldier_id for a in shift.assignments}

    # Show all active soldiers — no constraints for manual override
    # Only exclude soldiers already assigned to this specific shift
    soldiers = Soldier.query.filter(
        Soldier.is_active == True,
        ~Soldier.id.in_(assigned_ids),
    ).order_by(Soldier.last_name).all()

    # Compute needed roles for patrol posts
    needed_roles = []
    if shift.shift_type == 'patrol' and shift.post.role_requirements:
        current_assignments = [a for a in shift.assignments if a.status == 'assigned']
        role_slots = compute_role_slots(shift.post, current_assignments)
        needed_roles = [
            {'role': role_key, 'label': REQUIREMENT_ROLE_LABELS.get(role_key, role_key)}
            for role_key, count in role_slots
            for _ in range(count)
        ]

    role_labels = get_role_labels(current_user.mahlaka_id)
    return jsonify({
        'soldiers': [{
            'id': s.id,
            'full_name': s.full_name,
            'role': s.role,
            'role_label': role_labels.get(s.role, s.role),
        } for s in soldiers],
        'needed_roles': needed_roles,
    })


@api_bp.route('/assignments', methods=['POST'])
@admin_required
def create_assignment():
    data = request.get_json()
    shift = Shift.query.get_or_404(data['shift_id'])
    current_assignments = ShiftAssignment.query.filter_by(shift_id=shift.id).all()
    current_count = len(current_assignments)

    # Determine max capacity from the post's configuration
    max_count = shift.post.total_soldiers_required if shift.post else 1

    if current_count >= max_count:
        return jsonify({'error': f'המשמרת מלאה ({current_count}/{max_count})'}), 400

    assignment = ShiftAssignment(
        shift_id=data['shift_id'],
        soldier_id=data['soldier_id'],
        assigned_by='manual',
    )
    db.session.add(assignment)
    soldier = Soldier.query.get(data['soldier_id'])
    log_action('assignment.create', 'assignment', None,
               f'שיבוץ ידני: {soldier.full_name if soldier else data["soldier_id"]} למשמרת {shift.post.name} {shift.start_time.strftime("%d/%m %H:%M")}')
    db.session.commit()
    return jsonify({'id': assignment.id, 'status': 'assigned'}), 201


@api_bp.route('/assignments/<int:assignment_id>', methods=['DELETE'])
@admin_required
def delete_assignment(assignment_id):
    assignment = ShiftAssignment.query.get_or_404(assignment_id)
    soldier = Soldier.query.get(assignment.soldier_id)
    shift = Shift.query.get(assignment.shift_id)
    log_action('assignment.delete', 'assignment', assignment_id,
               f'הסרת שיבוץ: {soldier.full_name if soldier else "?"} מ{shift.post.name if shift else "?"} {shift.start_time.strftime("%d/%m %H:%M") if shift else ""}')
    db.session.delete(assignment)
    db.session.commit()
    return jsonify({'status': 'deleted'})


@api_bp.route('/assignments/swap', methods=['POST'])
@admin_required
def swap_assignments():
    data = request.get_json()
    a1 = ShiftAssignment.query.get_or_404(data['assignment_id_1'])
    a2 = ShiftAssignment.query.get_or_404(data['assignment_id_2'])
    s1 = Soldier.query.get(a1.soldier_id)
    s2 = Soldier.query.get(a2.soldier_id)
    a1.soldier_id, a2.soldier_id = a2.soldier_id, a1.soldier_id
    log_action('assignment.swap', 'assignment', None,
               f'החלפת שיבוצים: {s1.full_name if s1 else "?"} ↔ {s2.full_name if s2 else "?"}')
    db.session.commit()
    return jsonify({'status': 'swapped'})


@api_bp.route('/shifts/<int:shift_id>/lock', methods=['PATCH'])
@admin_required
def toggle_lock(shift_id):
    shift = Shift.query.get_or_404(shift_id)
    shift.is_locked = not shift.is_locked
    status = 'נעולה' if shift.is_locked else 'פתוחה'
    log_action('shift.lock', 'shift', shift.id,
               f'משמרת {shift.post.name} {shift.start_time.strftime("%d/%m %H:%M")}: {status}')
    db.session.commit()
    return jsonify({'id': shift.id, 'is_locked': shift.is_locked})


@api_bp.route('/shifts/<int:shift_id>/sync-standby', methods=['POST'])
@admin_required
def sync_standby(shift_id):
    """Re-copy assignments from source patrol shift to this standby shift."""
    standby = Shift.query.get_or_404(shift_id)

    if standby.shift_type != 'standby' or standby.source_shift_id is None:
        return jsonify({'error': 'Not a standby shift with a source patrol'}), 400

    # Remove existing assignments on this standby
    ShiftAssignment.query.filter_by(shift_id=standby.id).delete()

    # Copy assignments from the source patrol shift
    source_assignments = ShiftAssignment.query.filter_by(
        shift_id=standby.source_shift_id, status='assigned'
    ).all()

    count = 0
    for sa in source_assignments:
        assignment = ShiftAssignment(
            shift_id=standby.id,
            soldier_id=sa.soldier_id,
            assigned_by='auto',
        )
        db.session.add(assignment)
        count += 1

    log_action('shift.sync_standby', 'shift', standby.id,
               f'סנכרון כוננות: {count} שיבוצים הועתקו')
    db.session.commit()
    return jsonify({'status': 'synced', 'assignments_copied': count})


# ── Bulk Operations ──────────────────────────────────────────────

@api_bp.route('/shifts/bulk', methods=['DELETE'])
@admin_required
def bulk_delete_shifts():
    """Delete multiple shifts (and their linked standby shifts)."""
    data = request.get_json()
    shift_ids = data.get('shift_ids', [])
    if not shift_ids:
        return jsonify({'error': 'לא נבחרו משמרות'}), 400

    # Also find standby shifts linked to any of these shifts
    standby_ids = [s.id for s in Shift.query.filter(
        Shift.source_shift_id.in_(shift_ids)
    ).all()]
    all_ids = list(set(shift_ids + standby_ids))

    # Delete assignments then shifts
    ShiftAssignment.query.filter(ShiftAssignment.shift_id.in_(all_ids)).delete(synchronize_session=False)
    # Clear source_shift_id references first
    Shift.query.filter(Shift.source_shift_id.in_(all_ids)).update(
        {Shift.source_shift_id: None}, synchronize_session=False)
    count = Shift.query.filter(Shift.id.in_(all_ids)).delete(synchronize_session=False)
    log_action('shift.bulk_delete', 'shift', None, f'מחיקת {count} משמרות')
    db.session.commit()
    return jsonify({'deleted': count})


@api_bp.route('/shifts/bulk/lock', methods=['PATCH'])
@admin_required
def bulk_lock_shifts():
    """Lock or unlock multiple shifts."""
    data = request.get_json()
    shift_ids = data.get('shift_ids', [])
    is_locked = data.get('is_locked', True)
    if not shift_ids:
        return jsonify({'error': 'לא נבחרו משמרות'}), 400

    count = Shift.query.filter(Shift.id.in_(shift_ids)).update(
        {Shift.is_locked: is_locked}, synchronize_session=False)
    status = 'נעילת' if is_locked else 'שחרור'
    log_action('shift.bulk_lock', 'shift', None, f'{status} {count} משמרות')
    db.session.commit()
    return jsonify({'updated': count, 'is_locked': is_locked})


@api_bp.route('/shifts/bulk/times', methods=['PATCH'])
@admin_required
def bulk_change_times():
    """Update start/end times for multiple shifts."""
    data = request.get_json()
    shift_ids = data.get('shift_ids', [])
    start_str = data.get('start_time')  # "HH:MM"
    end_str = data.get('end_time')      # "HH:MM"
    if not shift_ids or not start_str or not end_str:
        return jsonify({'error': 'חסרים פרמטרים'}), 400

    new_start = time_type.fromisoformat(start_str)
    new_end = time_type.fromisoformat(end_str)

    shifts = Shift.query.filter(Shift.id.in_(shift_ids)).all()
    count = 0
    for shift in shifts:
        shift_date = shift.date
        shift.start_time = datetime.combine(shift_date, new_start)
        # If end <= start, it's overnight → end is next day
        if new_end <= new_start:
            shift.end_time = datetime.combine(shift_date + timedelta(days=1), new_end)
        else:
            shift.end_time = datetime.combine(shift_date, new_end)
        # Keep date field in sync with start_time
        shift.date = shift.start_time.date()
        count += 1

    log_action('shift.bulk_times', 'shift', None,
               f'שינוי שעות {count} משמרות: {start_str}-{end_str}')
    db.session.commit()
    return jsonify({'updated': count})


@api_bp.route('/shifts/bulk/assignments', methods=['DELETE'])
@admin_required
def bulk_clear_assignments():
    """Remove all assignments from multiple shifts."""
    data = request.get_json()
    shift_ids = data.get('shift_ids', [])
    if not shift_ids:
        return jsonify({'error': 'לא נבחרו משמרות'}), 400

    count = ShiftAssignment.query.filter(
        ShiftAssignment.shift_id.in_(shift_ids)
    ).delete(synchronize_session=False)
    log_action('assignment.bulk_clear', 'assignment', None,
               f'ניקוי שיבוצים מ-{len(shift_ids)} משמרות ({count} שיבוצים)')
    db.session.commit()
    return jsonify({'deleted': count})


# ── Bulk Soldier Operations ──────────────────────────────────────

@api_bp.route('/soldiers/bulk/send-home', methods=['POST'])
@admin_required
def bulk_send_home():
    """Send multiple soldiers home at once."""
    data = request.get_json()
    soldier_ids = data.get('soldier_ids', [])
    start_str = data.get('start_time')
    end_str = data.get('end_time')
    reason = data.get('reason', '')

    if not soldier_ids:
        return jsonify({'error': 'לא נבחרו חיילים'}), 400
    if not start_str or not end_str:
        return jsonify({'error': 'חסרים תאריכי התחלה וסיום'}), 400

    start_time = datetime.fromisoformat(start_str)
    end_time = datetime.fromisoformat(end_str)

    if end_time <= start_time:
        return jsonify({'error': 'זמן סיום חייב להיות אחרי זמן התחלה'}), 400

    soldiers = Soldier.query.filter(Soldier.id.in_(soldier_ids)).all()
    sent_count = 0
    total_removed = 0

    for soldier in soldiers:
        leave = SoldierHomeLeave(
            soldier_id=soldier.id,
            start_time=start_time,
            end_time=end_time,
            reason=reason,
        )
        db.session.add(leave)
        refresh_is_at_home(soldier)
        sent_count += 1

        # Auto-remove conflicting shift assignments
        removed = remove_conflicting_assignments(
            soldier.id, start_time, end_time,
            mahlaka_id=current_user.mahlaka_id,
        )
        total_removed += removed

    log_action('soldier.bulk_send_home', 'soldier', None,
               f'שליחה הביתה: {sent_count} חיילים, {total_removed} שיבוצים הוסרו')
    db.session.commit()
    return jsonify({
        'sent_home': sent_count,
        'assignments_removed': total_removed,
    })


@api_bp.route('/soldiers/bulk/return-home', methods=['POST'])
@admin_required
def bulk_return_to_base():
    """Return multiple soldiers to base at once."""
    data = request.get_json()
    soldier_ids = data.get('soldier_ids', [])

    if not soldier_ids:
        return jsonify({'error': 'לא נבחרו חיילים'}), 400

    now = datetime.now()
    soldiers = Soldier.query.filter(Soldier.id.in_(soldier_ids)).all()
    returned_count = 0

    for soldier in soldiers:
        # End all active leaves
        active_leaves = SoldierHomeLeave.query.filter(
            SoldierHomeLeave.soldier_id == soldier.id,
            SoldierHomeLeave.start_time <= now,
            SoldierHomeLeave.end_time >= now,
        ).all()
        for leave in active_leaves:
            if leave.start_time >= now:
                db.session.delete(leave)
            else:
                leave.end_time = now
        soldier.is_at_home = False
        returned_count += 1

    log_action('soldier.bulk_return', 'soldier', None,
               f'החזרה לבסיס: {returned_count} חיילים')
    db.session.commit()
    return jsonify({'returned': returned_count})


# ── Assignment Explanation ─────────────────────────────────────

@api_bp.route('/shifts/<int:shift_id>/assignments/<int:soldier_id>/explain')
def explain_assignment(shift_id, soldier_id):
    """Explain why a soldier was assigned to a shift.

    Re-runs the V2 engine filtering logic against all soldiers for this shift,
    showing which checks the assigned soldier passed and why others were blocked.
    """
    # Load assignment, shift, soldier
    assignment = ShiftAssignment.query.filter_by(
        shift_id=shift_id, soldier_id=soldier_id, status='assigned'
    ).first_or_404()
    shift = Shift.query.get_or_404(shift_id)
    assigned_soldier = Soldier.query.get_or_404(soldier_id)

    # Basic shift info
    type_labels = {'guard': 'שמירה', 'patrol': 'סיור', 'standby': 'כוננות'}
    result = {
        'soldier_name': assigned_soldier.full_name,
        'shift_info': {
            'post_name': shift.post.name,
            'time': f"{shift.start_time.strftime('%H:%M')}-{shift.end_time.strftime('%H:%M')}",
            'date': shift.date.strftime('%d/%m'),
            'type': type_labels.get(shift.shift_type, shift.shift_type),
        },
        'assigned_by': 'אוטומטי' if assignment.assigned_by == 'auto' else 'ידני',
        'assigned_at': assignment.assigned_at.strftime('%d/%m %H:%M') if assignment.assigned_at else '',
    }

    # Standby: simple explanation — mirrored from patrol
    if shift.shift_type == 'standby' and shift.source_shift_id:
        result['explanation'] = {
            'summary': 'שובץ ככיתת כוננות — שיקוף אוטומטי מהסיור המקושר',
            'rest_hours': None,
            'recent_shifts_count': None,
            'was_restricted': False,
        }
        result['other_candidates'] = []
        return jsonify(result)

    # Manual: no engine analysis needed
    if assignment.assigned_by != 'auto':
        result['explanation'] = {
            'summary': 'שובץ ידנית על ידי מפקד',
            'rest_hours': None,
            'recent_shifts_count': None,
            'was_restricted': False,
        }
        result['other_candidates'] = []
        return jsonify(result)

    # ── Auto assignment: replay V2 engine checks ──

    mahlaka_id = getattr(current_user, 'mahlaka_id', None)
    if mahlaka_id:
        role_map = get_role_map(mahlaka_id)
        role_labels = get_role_labels(mahlaka_id)
    else:
        from app.models.post import REQUIREMENT_ROLE_MAP
        role_map = REQUIREMENT_ROLE_MAP
        role_labels = ROLE_LABELS

    # Determine acceptable roles for this shift's slot
    acceptable_roles = None
    if shift.shift_type == 'patrol' and shift.post.role_requirements:
        current_asg = ShiftAssignment.query.filter_by(
            shift_id=shift.id, status='assigned'
        ).all()
        # Exclude the target soldier to simulate pre-assignment state
        other_asg = [a for a in current_asg if a.soldier_id != soldier_id]
        role_slots = compute_role_slots(shift.post, other_asg, role_map)
        # Find which slot this soldier fills
        for rk, cnt in role_slots:
            if rk is not None:
                slot_roles = role_map.get(rk, set())
                if assigned_soldier.role in slot_roles:
                    acceptable_roles = slot_roles
                    break
            else:
                acceptable_roles = None
                break
        if acceptable_roles is None and role_slots:
            # Fallback: use the first available slot
            rk = role_slots[0][0]
            if rk:
                acceptable_roles = role_map.get(rk, set())

    # Load all active+available soldiers
    soldiers = Soldier.query.filter_by(is_active=True, is_available=True).all()

    # Build blocked intervals
    soldier_ids = [s.id for s in soldiers]
    constraints = SoldierConstraint.query.filter(
        SoldierConstraint.soldier_id.in_(soldier_ids),
    ).all()
    week_start = shift.date - timedelta(days=shift.date.weekday() + 1)  # Sunday
    if shift.date.weekday() == 6:  # Already Sunday
        week_start = shift.date
    week_end = week_start + timedelta(days=7)
    blocked = _build_blocked_intervals(constraints, week_start, week_end)
    _add_home_leave_intervals(blocked, soldier_ids, week_start, week_end)

    # Build assigned_intervals and last_shift_end from existing assignments
    # EXCLUDE the target assignment to simulate pre-assignment state
    lookback_start = shift.date - timedelta(days=2)
    existing = ShiftAssignment.query.join(Shift).filter(
        Shift.date >= lookback_start,
        Shift.date < week_end,
        ShiftAssignment.status == 'assigned',
    ).all()

    assigned_intervals = {s.id: [] for s in soldiers}
    last_shift_end = {s.id: None for s in soldiers}
    last_shift_duration = {s.id: None for s in soldiers}
    recent_shift_dates = {s.id: [] for s in soldiers}

    # Load config for fairness parameters
    cfg = get_config(current_user.mahlaka_id)
    fairness_days = cfg.fairness_window_days if cfg else 2

    # Sort existing by time for correct last_shift tracking
    existing.sort(key=lambda ea: ea.shift.end_time)
    for ea in existing:
        # Skip the target assignment itself
        if ea.shift_id == shift_id and ea.soldier_id == soldier_id:
            continue
        # Only include shifts that START before the target shift, to simulate
        # the chronological state at assignment time (V2 processes in order).
        if ea.shift.start_time >= shift.start_time and ea.shift_id != shift_id:
            continue
        if ea.soldier_id in assigned_intervals:
            assigned_intervals[ea.soldier_id].append(
                (ea.shift.start_time, ea.shift.end_time)
            )
            # Standby is always rest — skip for rest tracking
            is_standby = ea.shift.shift_type == 'standby'
            if not is_standby:
                end = ea.shift.end_time
                cur = last_shift_end[ea.soldier_id]
                if cur is None or end > cur:
                    last_shift_end[ea.soldier_id] = end
                    duration = (ea.shift.end_time - ea.shift.start_time).total_seconds() / 3600
                    last_shift_duration[ea.soldier_id] = duration
            else:
                # Standby is rest — clear required rest
                if ea.soldier_id in last_shift_duration:
                    cur_end = last_shift_end.get(ea.soldier_id)
                    if cur_end is None or ea.shift.end_time > cur_end:
                        last_shift_duration[ea.soldier_id] = None
            # Track recent dates (non-standby)
            if not is_standby and ea.soldier_id in recent_shift_dates:
                recent_shift_dates[ea.soldier_id].append(ea.shift.date)

    # Fairness window (configurable)
    window_days = {shift.date - timedelta(days=i) for i in range(fairness_days)}

    def recent_count(sid):
        return sum(1 for d in recent_shift_dates.get(sid, []) if d in window_days)

    # Post name for exclusion check
    post_name = shift.post.name if shift.post else ''

    # ── Compute explanation for the assigned soldier first ──
    # Always compute, even if soldier is currently blocked (they may have
    # gone on home leave or become unavailable AFTER assignment).
    asg_rest = _get_rest_hours(soldier_id, shift, last_shift_end)
    asg_rc = recent_count(soldier_id)
    asg_restricted = assigned_soldier.restricted_to_post_id == shift.post_id
    assigned_explanation = {
        'rest_hours': round(asg_rest, 1) if asg_rest is not None else None,
        'recent_shifts_count': asg_rc,
        'was_restricted': asg_restricted,
        'summary': None,
    }

    # ── Evaluate all other soldiers ──
    other_candidates = []

    for soldier in soldiers:
        if soldier.id == soldier_id:
            continue  # already handled above

        status = None
        detail = ''
        sol_role_label = role_labels.get(soldier.role, soldier.role)

        # Check 1: Role
        if acceptable_roles is not None and soldier.role not in acceptable_roles:
            status = 'blocked_role'
            detail = f'תפקיד {sol_role_label} לא מתאים למשבצת'
        # Check 2: Post restriction
        elif soldier.restricted_to_post_id is not None and shift.post_id != soldier.restricted_to_post_id:
            restricted_post = soldier.restricted_to_post
            rp_name = restricted_post.name if restricted_post else '?'
            status = 'blocked_restriction'
            detail = f'מוגבל לעמדה {rp_name}'
        # Check 3: Post exclusion by role (per-post configuration)
        elif shift.post and soldier.role in shift.post.excluded_roles:
            status = 'blocked_post_exclusion'
            detail = f'תפקיד {sol_role_label} לא יכול לשרת ב{post_name}'
        # Check 4: Constraint / home leave
        elif _is_blocked(soldier.id, shift, blocked):
            # Determine if it's home leave
            is_home = False
            for iv in blocked.get(soldier.id, []):
                if len(iv) == 3 and iv[2] == 'home_leave':
                    if iv[0] <= shift.start_time < iv[1]:
                        is_home = True
                        break
            if is_home:
                status = 'blocked_home_leave'
                detail = 'בחופשת בית'
            else:
                status = 'blocked_constraint'
                detail = 'אילוץ אי-זמינות'
        # Check 5: Overlap
        elif _has_overlap(soldier.id, shift, assigned_intervals):
            status = 'blocked_overlap'
            detail = 'חפיפה עם משמרת אחרת'
        else:
            # Check 6: Dynamic rest — rest ≥ previous shift duration
            rest = _get_rest_hours(soldier.id, shift, last_shift_end)
            required_rest = _get_required_rest(soldier.id, last_shift_duration)
            hard_min = required_rest * 0.5
            if rest is not None and required_rest > 0 and rest < hard_min:
                status = 'blocked_rest'
                detail = f'מנוחה {round(rest, 1)} שעות (נדרש {round(required_rest, 1)})'
            else:
                # Soldier is eligible
                rc = recent_count(soldier.id)
                status = 'eligible'
                if rest is not None and required_rest > 0 and rest < required_rest:
                    detail = f'זמין (מנוחה {round(rest, 1)} שעות, {rc} משמרות בחלון)'
                else:
                    detail = f'זמין — {rc} משמרות בחלון'

        other_candidates.append({
            'soldier_name': soldier.full_name,
            'status': status,
            'detail': detail,
        })

    result['explanation'] = assigned_explanation
    result['other_candidates'] = other_candidates
    return jsonify(result)
