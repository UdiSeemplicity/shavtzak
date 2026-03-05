from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from app.blueprints.soldiers import soldiers_bp
from app.extensions import db
from app.models.soldier import Soldier, SoldierConstraint
from app.models.assignment import ShiftAssignment
from app.models.shift import Shift
from datetime import datetime, date


@soldiers_bp.before_request
@login_required
def require_admin():
    if not current_user.is_admin:
        abort(403)


@soldiers_bp.route('/')
def list_soldiers():
    soldiers = Soldier.query.filter_by(is_active=True).order_by(Soldier.last_name).all()
    return render_template('soldiers/list.html', soldiers=soldiers)


@soldiers_bp.route('/new', methods=['GET', 'POST'])
def new_soldier():
    if request.method == 'POST':
        soldier = Soldier(
            first_name=request.form['first_name'],
            last_name=request.form['last_name'],
            phone=request.form.get('phone', ''),
            role=request.form.get('role', 'soldier'),
            notes=request.form.get('notes', ''),
        )
        db.session.add(soldier)
        db.session.commit()
        flash('החייל נוסף בהצלחה', 'success')
        return redirect(url_for('soldiers.list_soldiers'))
    return render_template('soldiers/form.html', soldier=None)


@soldiers_bp.route('/<int:soldier_id>')
def detail(soldier_id):
    soldier = Soldier.query.get_or_404(soldier_id)
    return render_template('soldiers/detail.html', soldier=soldier)


@soldiers_bp.route('/<int:soldier_id>/edit', methods=['GET', 'POST'])
def edit_soldier(soldier_id):
    soldier = Soldier.query.get_or_404(soldier_id)
    if request.method == 'POST':
        soldier.first_name = request.form['first_name']
        soldier.last_name = request.form['last_name']
        soldier.phone = request.form.get('phone', '')
        soldier.role = request.form.get('role', 'soldier')
        soldier.notes = request.form.get('notes', '')
        db.session.commit()
        flash('פרטי החייל עודכנו', 'success')
        return redirect(url_for('soldiers.detail', soldier_id=soldier.id))
    return render_template('soldiers/form.html', soldier=soldier)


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

    db.session.commit()
    flash(f'החייל הוסר ו-{len(all_assignments)} שיבוצים בוטלו', 'success')
    return redirect(url_for('soldiers.list_soldiers'))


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
    db.session.commit()
    flash('האילוץ נוסף', 'success')
    return redirect(url_for('soldiers.detail', soldier_id=soldier.id))


@soldiers_bp.route('/<int:soldier_id>/constraints/<int:constraint_id>/delete', methods=['POST'])
def delete_constraint(soldier_id, constraint_id):
    constraint = SoldierConstraint.query.get_or_404(constraint_id)
    db.session.delete(constraint)
    db.session.commit()
    flash('האילוץ הוסר', 'success')
    return redirect(url_for('soldiers.detail', soldier_id=soldier_id))
