from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from app.blueprints.mahlakas import mahlakas_bp
from app.extensions import db
from app.models.mahlaka import Mahlaka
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
