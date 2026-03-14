from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from app.blueprints.soldiers import soldiers_bp
from app.extensions import db
from app.models.soldier import Soldier, SoldierConstraint, SoldierHomeLeave, refresh_is_at_home, batch_refresh_at_home
from app.models.assignment import ShiftAssignment
from app.models.shift import Shift
from app.models.post import Post
from app.models.role import get_role_labels, get_roles_list
from app.services.assignment_engine import remove_conflicting_assignments
from app.services.audit import log_action
from datetime import datetime, date, timedelta, time


@soldiers_bp.before_request
@login_required
def require_admin():
    if not current_user.is_admin:
        abort(403)


@soldiers_bp.route('/')
def list_soldiers():
    # Batch refresh is_at_home based on home leave dates
    batch_refresh_at_home()

    soldiers = Soldier.query.filter_by(is_active=True).order_by(Soldier.last_name).all()
    now = datetime.now()
    today = date.today()
    # Build set of soldier IDs that have active or future blocks
    blocked_ids = set()
    for s in soldiers:
        for c in s.constraints:
            if c.constraint_type == 'unavailable' and (c.end_time > now or c.is_recurring):
                blocked_ids.add(s.id)
                break
    # Build leave end dates for display
    leave_end_dates = {}
    active_leaves = SoldierHomeLeave.query.filter(
        SoldierHomeLeave.start_time <= now,
        SoldierHomeLeave.end_time >= now,
    ).all()
    for leave in active_leaves:
        leave_end_dates[leave.soldier_id] = leave.end_time

    role_labels = get_role_labels(current_user.mahlaka_id)
    return render_template('soldiers/list.html', soldiers=soldiers, blocked_ids=blocked_ids,
                           role_labels=role_labels, now=now, leave_end_dates=leave_end_dates)


@soldiers_bp.route('/new', methods=['GET', 'POST'])
def new_soldier():
    if request.method == 'POST':
        restricted = request.form.get('restricted_to_post_id')
        soldier = Soldier(
            first_name=request.form['first_name'],
            last_name=request.form['last_name'],
            phone=request.form.get('phone', ''),
            role=request.form.get('role', 'soldier'),
            notes=request.form.get('notes', ''),
            restricted_to_post_id=int(restricted) if restricted else None,
        )
        db.session.add(soldier)
        db.session.flush()
        log_action('soldier.create', 'soldier', soldier.id, f'חייל חדש: {soldier.full_name}')
        db.session.commit()
        flash('החייל נוסף בהצלחה', 'success')
        return redirect(url_for('soldiers.list_soldiers'))
    posts = Post.query.filter_by(is_active=True).order_by(Post.name).all()
    roles = get_roles_list(current_user.mahlaka_id)
    return render_template('soldiers/form.html', soldier=None, posts=posts, roles=roles)


@soldiers_bp.route('/<int:soldier_id>')
def detail(soldier_id):
    soldier = Soldier.query.get_or_404(soldier_id)
    now = datetime.now()
    today = date.today()

    # Refresh is_at_home for this soldier
    refresh_is_at_home(soldier)
    db.session.commit()

    # Split constraints into future/active and past
    active_constraints = []
    past_constraints = []
    for c in soldier.constraints:
        if c.end_time > now or c.is_recurring:
            active_constraints.append(c)
        else:
            past_constraints.append(c)
    # Sort: active by start_time ascending, past by end_time descending
    active_constraints.sort(key=lambda c: c.start_time)
    past_constraints.sort(key=lambda c: c.end_time, reverse=True)

    # Home leaves: active/future and past
    active_leaves = SoldierHomeLeave.query.filter(
        SoldierHomeLeave.soldier_id == soldier.id,
        SoldierHomeLeave.end_time >= now,
    ).order_by(SoldierHomeLeave.start_time).all()
    past_leaves = SoldierHomeLeave.query.filter(
        SoldierHomeLeave.soldier_id == soldier.id,
        SoldierHomeLeave.end_time < now,
    ).order_by(SoldierHomeLeave.end_time.desc()).all()

    role_labels = get_role_labels(current_user.mahlaka_id)
    return render_template('soldiers/detail.html', soldier=soldier,
                           now=now, today=today,
                           active_constraints=active_constraints,
                           past_constraints=past_constraints,
                           active_leaves=active_leaves,
                           past_leaves=past_leaves,
                           role_labels=role_labels)


@soldiers_bp.route('/<int:soldier_id>/edit', methods=['GET', 'POST'])
def edit_soldier(soldier_id):
    soldier = Soldier.query.get_or_404(soldier_id)
    if request.method == 'POST':
        restricted = request.form.get('restricted_to_post_id')
        soldier.first_name = request.form['first_name']
        soldier.last_name = request.form['last_name']
        soldier.phone = request.form.get('phone', '')
        soldier.role = request.form.get('role', 'soldier')
        soldier.notes = request.form.get('notes', '')
        soldier.restricted_to_post_id = int(restricted) if restricted else None
        log_action('soldier.edit', 'soldier', soldier.id, f'עריכת חייל: {soldier.full_name}')
        db.session.commit()
        flash('פרטי החייל עודכנו', 'success')
        return redirect(url_for('soldiers.detail', soldier_id=soldier.id))
    posts = Post.query.filter_by(is_active=True).order_by(Post.name).all()
    roles = get_roles_list(current_user.mahlaka_id)
    return render_template('soldiers/form.html', soldier=soldier, posts=posts, roles=roles)


@soldiers_bp.route('/<int:soldier_id>/delete', methods=['POST'])
def delete_soldier(soldier_id):
    soldier = Soldier.query.get_or_404(soldier_id)
    soldier.is_active = False

    # Remove all shift assignments for this soldier
    all_assignments = ShiftAssignment.query.filter(
        ShiftAssignment.soldier_id == soldier_id,
    ).all()
    for assignment in all_assignments:
        db.session.delete(assignment)

    log_action('soldier.delete', 'soldier', soldier.id, f'הסרת חייל: {soldier.full_name}')
    db.session.commit()
    flash(f'החייל הוסר ו-{len(all_assignments)} שיבוצים בוטלו', 'success')
    return redirect(url_for('soldiers.list_soldiers'))


@soldiers_bp.route('/<int:soldier_id>/quick-block', methods=['POST'])
def quick_block(soldier_id):
    """Quick block a soldier for a date/time range."""
    soldier = Soldier.query.get_or_404(soldier_id)
    start_str = request.form.get('block_start')
    end_str = request.form.get('block_end')
    reason = request.form.get('reason', '')

    if not start_str or not end_str:
        flash('יש לבחור תאריך התחלה וסיום', 'error')
        return redirect(url_for('soldiers.detail', soldier_id=soldier.id))

    start_time = datetime.fromisoformat(start_str)
    end_time = datetime.fromisoformat(end_str)

    if end_time <= start_time:
        flash('זמן סיום חייב להיות אחרי זמן התחלה', 'error')
        return redirect(url_for('soldiers.detail', soldier_id=soldier.id))

    constraint = SoldierConstraint(
        soldier_id=soldier.id,
        constraint_type='unavailable',
        start_time=start_time,
        end_time=end_time,
        reason=reason,
        is_recurring=False,
    )
    db.session.add(constraint)
    log_action('soldier.block', 'soldier', soldier.id,
               f'חסימת {soldier.full_name}: {start_time.strftime("%d/%m %H:%M")} - {end_time.strftime("%d/%m %H:%M")}')
    db.session.commit()

    # Auto-remove from conflicting shifts
    removed = remove_conflicting_assignments(
        soldier.id, start_time, end_time,
        mahlaka_id=current_user.mahlaka_id,
    )

    # Build descriptive flash message
    if start_time.time() == time(0, 0) and end_time.time() == time(23, 59):
        days = (end_time.date() - start_time.date()).days + 1
        msg = f'החייל חסום ל-{days} ימים ({start_time.strftime("%d/%m")} - {end_time.strftime("%d/%m")})'
    else:
        msg = f'החייל חסום מ-{start_time.strftime("%d/%m %H:%M")} עד {end_time.strftime("%d/%m %H:%M")}'

    if removed:
        msg += f' · הוסר מ-{removed} משמרות'
    flash(msg, 'success')
    return redirect(url_for('soldiers.detail', soldier_id=soldier.id))


@soldiers_bp.route('/<int:soldier_id>/constraints/new', methods=['POST'])
def add_constraint(soldier_id):
    soldier = Soldier.query.get_or_404(soldier_id)
    constraint = SoldierConstraint(
        soldier_id=soldier.id,
        constraint_type=request.form['constraint_type'],
        start_time=datetime.fromisoformat(request.form['start_time']),
        end_time=datetime.fromisoformat(request.form['end_time']),
        reason=request.form.get('reason', ''),
        is_recurring='is_recurring' in request.form,
        day_of_week=int(request.form['day_of_week']) if request.form.get('day_of_week') else None,
    )
    db.session.add(constraint)
    log_action('soldier.constraint_add', 'soldier', soldier.id,
               f'אילוץ חדש ל{soldier.full_name}')
    db.session.commit()

    msg = 'האילוץ נוסף'

    # Auto-remove conflicting assignments for 'unavailable' constraints
    if constraint.constraint_type == 'unavailable':
        if constraint.is_recurring and constraint.day_of_week is not None:
            # For recurring constraints, check the next 4 weeks
            total_removed = 0
            today = date.today()
            for week_offset in range(4):
                check_date = today + timedelta(weeks=week_offset)
                # Find the matching weekday in this week
                days_ahead = constraint.day_of_week - check_date.weekday()
                if days_ahead < 0:
                    days_ahead += 7
                target_day = check_date + timedelta(days=days_ahead)
                c_start = datetime.combine(target_day, constraint.start_time.time())
                c_end = datetime.combine(target_day, constraint.end_time.time())
                if c_end <= c_start:
                    c_end += timedelta(days=1)
                total_removed += remove_conflicting_assignments(
                    soldier.id, c_start, c_end,
                    mahlaka_id=current_user.mahlaka_id,
                )
            if total_removed:
                msg += f' · הוסר מ-{total_removed} משמרות'
        else:
            # One-time constraint
            removed = remove_conflicting_assignments(
                soldier.id, constraint.start_time, constraint.end_time,
                mahlaka_id=current_user.mahlaka_id,
            )
            if removed:
                msg += f' · הוסר מ-{removed} משמרות'

    flash(msg, 'success')
    return redirect(url_for('soldiers.detail', soldier_id=soldier.id))


@soldiers_bp.route('/<int:soldier_id>/constraints/<int:constraint_id>/delete', methods=['POST'])
def delete_constraint(soldier_id, constraint_id):
    constraint = SoldierConstraint.query.get_or_404(constraint_id)
    soldier = Soldier.query.get_or_404(soldier_id)
    log_action('soldier.constraint_delete', 'soldier', soldier_id,
               f'הסרת אילוץ מ{soldier.full_name}')
    db.session.delete(constraint)
    db.session.commit()
    flash('האילוץ הוסר', 'success')
    return redirect(url_for('soldiers.detail', soldier_id=soldier_id))


# ── Home Leave Management ─────────────────────────────────────

@soldiers_bp.route('/<int:soldier_id>/home-leave', methods=['POST'])
def add_home_leave(soldier_id):
    """Create a home leave period for a soldier."""
    soldier = Soldier.query.get_or_404(soldier_id)
    start_str = request.form.get('start_time')
    end_str = request.form.get('end_time')
    reason = request.form.get('reason', '')

    if not start_str or not end_str:
        flash('יש לבחור תאריך ושעת התחלה וסיום', 'error')
        return redirect(url_for('soldiers.detail', soldier_id=soldier.id))

    start_time = datetime.fromisoformat(start_str)
    end_time = datetime.fromisoformat(end_str)

    if end_time <= start_time:
        flash('זמן סיום חייב להיות אחרי זמן התחלה', 'error')
        return redirect(url_for('soldiers.detail', soldier_id=soldier.id))

    leave = SoldierHomeLeave(
        soldier_id=soldier.id,
        start_time=start_time,
        end_time=end_time,
        reason=reason,
    )
    db.session.add(leave)

    # Update is_at_home flag
    refresh_is_at_home(soldier)
    log_action('soldier.home_leave', 'soldier', soldier.id,
               f'{soldier.full_name} נשלח הביתה: {start_time.strftime("%d/%m")} - {end_time.strftime("%d/%m")}')
    db.session.commit()

    # Auto-remove conflicting shift assignments
    removed = remove_conflicting_assignments(
        soldier.id, start_time, end_time,
        mahlaka_id=current_user.mahlaka_id,
    )

    days = (end_time.date() - start_time.date()).days + 1
    msg = f'החייל נשלח הביתה ל-{days} ימים ({start_time.strftime("%d/%m %H:%M")} - {end_time.strftime("%d/%m %H:%M")})'
    if removed:
        msg += f' · הוסר מ-{removed} משמרות'
    flash(msg, 'success')
    return redirect(url_for('soldiers.detail', soldier_id=soldier.id))


@soldiers_bp.route('/<int:soldier_id>/home-leave/<int:leave_id>/delete', methods=['POST'])
def delete_home_leave(soldier_id, leave_id):
    """Delete a home leave and return soldier to base."""
    leave = SoldierHomeLeave.query.get_or_404(leave_id)
    soldier = Soldier.query.get_or_404(soldier_id)
    log_action('soldier.home_leave_delete', 'soldier', soldier_id,
               f'{soldier.full_name} חזר לבסיס')
    db.session.delete(leave)

    # Update is_at_home flag
    refresh_is_at_home(soldier)
    db.session.commit()

    flash('החייל חזר לבסיס', 'success')
    return redirect(url_for('soldiers.detail', soldier_id=soldier_id))


@soldiers_bp.route('/<int:soldier_id>/home-leave/<int:leave_id>/edit', methods=['POST'])
def edit_home_leave(soldier_id, leave_id):
    """Update home leave end time."""
    leave = SoldierHomeLeave.query.get_or_404(leave_id)
    soldier = Soldier.query.get_or_404(soldier_id)

    end_str = request.form.get('end_time')
    reason = request.form.get('reason')

    if end_str:
        new_end = datetime.fromisoformat(end_str)
        old_end = leave.end_time
        leave.end_time = new_end

        # If extended, auto-remove newly conflicting assignments
        if new_end > old_end:
            remove_conflicting_assignments(
                soldier.id, old_end, new_end,
                mahlaka_id=current_user.mahlaka_id,
            )

    if reason is not None:
        leave.reason = reason

    # Update is_at_home flag
    refresh_is_at_home(soldier)
    log_action('soldier.home_leave_edit', 'soldier', soldier_id,
               f'עדכון יציאה הביתה של {soldier.full_name}')
    db.session.commit()

    flash('היציאה הביתה עודכנה', 'success')
    return redirect(url_for('soldiers.detail', soldier_id=soldier_id))
