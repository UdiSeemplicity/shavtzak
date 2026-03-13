from flask import render_template, request, redirect, url_for, flash
from flask_login import login_user, logout_user, login_required
from app.blueprints.auth import auth_bp
from app.models.user import User
from app.models.mahlaka import Mahlaka
from app.extensions import db


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        mahlaka_id = request.form.get('mahlaka_id', type=int)
        # Must skip tenant filter — user not authenticated yet
        user = db.session.execute(
            db.select(User).filter_by(username=username, mahlaka_id=mahlaka_id),
            execution_options={"skip_tenant_filter": True}
        ).scalar_one_or_none()

        remember = 'remember' in request.form
        if user and user.check_password(password):
            login_user(user, remember=remember)
            next_page = request.args.get('next')
            flash('התחברת בהצלחה', 'success')
            return redirect(next_page or url_for('schedule.weekly_view'))

        flash('שם משתמש או סיסמה שגויים', 'error')

    mahlakas = Mahlaka.query.filter_by(is_active=True).order_by(Mahlaka.name).all()
    return render_template('auth/login.html', mahlakas=mahlakas)


@auth_bp.route('/logout')
@login_required
def logout():
    logout_user()
    flash('התנתקת בהצלחה', 'success')
    return redirect(url_for('auth.login'))
