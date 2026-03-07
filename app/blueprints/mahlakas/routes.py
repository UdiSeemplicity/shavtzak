from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from app.blueprints.mahlakas import mahlakas_bp
from app.extensions import db
from app.models.mahlaka import Mahlaka
from app.models.mahlaka_config import MahlakaConfig, get_config, DEFAULTS
from app.models.user import User


@mahlakas_bp.before_request
@login_required
def require_admin():
    if not current_user.is_admin:
        abort(403)


@mahlakas_bp.route('/')
def list_mahlakas():
    """List all mahlakas — admin sees only their own mahlaka."""
    mahlaka = current_user.mahlaka
    users = User.query.filter_by(mahlaka_id=mahlaka.id).all()
    return render_template('mahlakas/list.html', mahlaka=mahlaka, users=users)


@mahlakas_bp.route('/users/new', methods=['GET', 'POST'])
def new_user():
    """Create a new user in the current mahlaka."""
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        display_name = request.form.get('display_name', '').strip()
        role = request.form.get('role', 'viewer')

        if not username or not password:
            flash('שם משתמש וסיסמה הם שדות חובה', 'error')
            return render_template('mahlakas/user_form.html')

        # Check uniqueness within the same mahlaka
        existing = User.query.filter_by(username=username).first()
        if existing:
            flash(f'שם משתמש "{username}" כבר קיים במחלקה', 'error')
            return render_template('mahlakas/user_form.html')

        if role not in ('admin', 'viewer'):
            role = 'viewer'

        user = User(
            username=username,
            role=role,
            display_name=display_name or username,
            mahlaka_id=current_user.mahlaka_id,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        flash(f'משתמש "{username}" נוצר בהצלחה', 'success')
        return redirect(url_for('mahlakas.list_mahlakas'))

    return render_template('mahlakas/user_form.html')


@mahlakas_bp.route('/users/<int:user_id>/delete', methods=['POST'])
def delete_user(user_id):
    """Delete a user (cannot delete yourself)."""
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        flash('לא ניתן למחוק את עצמך', 'error')
        return redirect(url_for('mahlakas.list_mahlakas'))

    username = user.username
    db.session.delete(user)
    db.session.commit()
    flash(f'משתמש "{username}" נמחק', 'success')
    return redirect(url_for('mahlakas.list_mahlakas'))


@mahlakas_bp.route('/settings', methods=['GET', 'POST'])
def settings():
    """Edit scheduling settings for the current mahlaka."""
    cfg = get_config(current_user.mahlaka_id)

    if request.method == 'POST':
        cfg.minimum_rest_hours = int(request.form.get('minimum_rest_hours', 8))
        cfg.history_window_days = int(request.form.get('history_window_days', 11))
        cfg.weight_total_shifts = float(request.form.get('weight_total_shifts', 10.0))
        cfg.weight_type_shifts = float(request.form.get('weight_type_shifts', 5.0))
        cfg.weight_rest_per_hour = float(request.form.get('weight_rest_per_hour', 0.5))
        cfg.weight_post_repeat = float(request.form.get('weight_post_repeat', 8.0))
        cfg.weight_post_concentration = float(request.form.get('weight_post_concentration', 15.0))
        cfg.weight_restricted_role = float(request.form.get('weight_restricted_role', 30.0))
        cfg.weight_tired_penalty = float(request.form.get('weight_tired_penalty', 50.0))
        cfg.tiebreaker_max = float(request.form.get('tiebreaker_max', 0.5))
        cfg.concentration_threshold = int(request.form.get('concentration_threshold', 85))
        cfg.imbalance_threshold = int(request.form.get('imbalance_threshold', 3))
        db.session.commit()
        flash('הגדרות שיבוץ עודכנו בהצלחה', 'success')
        return redirect(url_for('mahlakas.settings'))

    return render_template('mahlakas/settings.html', config=cfg)


@mahlakas_bp.route('/settings/reset', methods=['POST'])
def reset_settings():
    """Reset scheduling settings to defaults."""
    cfg = get_config(current_user.mahlaka_id)
    for key, default_val in DEFAULTS.items():
        setattr(cfg, key, default_val)
    db.session.commit()
    flash('הגדרות שיבוץ אופסו לברירת מחדל', 'success')
    return redirect(url_for('mahlakas.settings'))
