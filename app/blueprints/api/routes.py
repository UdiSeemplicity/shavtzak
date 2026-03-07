from flask import jsonify, request
from flask_login import current_user
from app.blueprints.api import api_bp
from app.auth_utils import admin_required
from app.extensions import db
from app.models.soldier import Soldier
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.post import REQUIREMENT_ROLE_LABELS
from app.models.role import get_role_labels
from app.services.assignment_engine import compute_role_slots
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
    db.session.commit()
    return jsonify({'id': soldier.id, 'is_available': soldier.is_available})


@api_bp.route('/soldiers/<int:soldier_id>/at-home', methods=['PATCH'])
@admin_required
def toggle_at_home(soldier_id):
    soldier = Soldier.query.get_or_404(soldier_id)
    soldier.is_at_home = not soldier.is_at_home
    db.session.commit()
    return jsonify({'id': soldier.id, 'is_at_home': soldier.is_at_home})


@api_bp.route('/shifts/<int:shift_id>/available-soldiers')
def available_soldiers(shift_id):
    shift = Shift.query.get_or_404(shift_id)
    assigned_ids = {a.soldier_id for a in shift.assignments}

    # Find soldiers not assigned to overlapping shifts
    overlapping = db.session.query(ShiftAssignment.soldier_id).join(Shift).filter(
        Shift.start_time < shift.end_time,
        Shift.end_time > shift.start_time,
        ShiftAssignment.status == 'assigned',
    ).all()
    busy_ids = {r[0] for r in overlapping}

    # Show all active soldiers (including is_available=False for manual assignment)
    # But exclude soldiers who are at home
    soldiers = Soldier.query.filter(
        Soldier.is_active == True,
        Soldier.is_at_home == False,
        ~Soldier.id.in_(assigned_ids | busy_ids),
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
    assignment = ShiftAssignment(
        shift_id=data['shift_id'],
        soldier_id=data['soldier_id'],
        assigned_by='manual',
    )
    db.session.add(assignment)
    db.session.commit()
    return jsonify({'id': assignment.id, 'status': 'assigned'}), 201


@api_bp.route('/assignments/<int:assignment_id>', methods=['DELETE'])
@admin_required
def delete_assignment(assignment_id):
    assignment = ShiftAssignment.query.get_or_404(assignment_id)
    db.session.delete(assignment)
    db.session.commit()
    return jsonify({'status': 'deleted'})


@api_bp.route('/assignments/swap', methods=['POST'])
@admin_required
def swap_assignments():
    data = request.get_json()
    a1 = ShiftAssignment.query.get_or_404(data['assignment_id_1'])
    a2 = ShiftAssignment.query.get_or_404(data['assignment_id_2'])
    a1.soldier_id, a2.soldier_id = a2.soldier_id, a1.soldier_id
    db.session.commit()
    return jsonify({'status': 'swapped'})


@api_bp.route('/shifts/<int:shift_id>/lock', methods=['PATCH'])
@admin_required
def toggle_lock(shift_id):
    shift = Shift.query.get_or_404(shift_id)
    shift.is_locked = not shift.is_locked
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
    db.session.commit()
    return jsonify({'deleted': count})
