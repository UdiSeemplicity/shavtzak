from flask import render_template, request, redirect, url_for, flash
from flask_login import login_user, logout_user, login_required
from app.blueprints.auth import auth_bp
from app.models.user import User
from app.models.mahlaka import Mahlaka
from app.extensions import db
from app.services.invitation import verify_invitation_token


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

        if user and not user.invitation_accepted:
            flash('יש להפעיל את החשבון דרך הקישור שנשלח', 'error')
        elif user and user.check_password(password):
            remember = 'remember' in request.form
            login_user(user, remember=remember)
            next_page = request.args.get('next')
            flash('התחברת בהצלחה', 'success')
            return redirect(next_page or url_for('schedule.weekly_view'))
        else:
            flash('שם משתמש או סיסמה שגויים', 'error')

    mahlakas = Mahlaka.query.filter_by(is_active=True).order_by(Mahlaka.name).all()
    return render_template('auth/login.html', mahlakas=mahlakas)


@auth_bp.route('/logout')
@login_required
def logout():
    logout_user()
    flash('התנתקת בהצלחה', 'success')
    return redirect(url_for('auth.login'))


@auth_bp.route('/accept-invite/<token>', methods=['GET', 'POST'])
def accept_invite(token):
    user_id = verify_invitation_token(token)
    if user_id is None:
        flash('הקישור לא תקף או שפג תוקפו', 'error')
        return redirect(url_for('auth.login'))

    # Must skip tenant filter — user not logged in
    user = db.session.execute(
        db.select(User).filter_by(id=user_id),
        execution_options={"skip_tenant_filter": True}
    ).scalar_one_or_none()

    if not user or user.invitation_accepted:
        flash('החשבון כבר הופעל או שהקישור לא תקף', 'error')
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        password = request.form.get('password', '')
        confirm = request.form.get('confirm_password', '')

        if len(password) < 6:
            flash('הסיסמה חייבת להיות לפחות 6 תווים', 'error')
            return render_template('auth/accept_invite.html', user=user)

        if password != confirm:
            flash('הסיסמאות לא תואמות', 'error')
            return render_template('auth/accept_invite.html', user=user)

        user.set_password(password)
        user.invitation_accepted = True
        db.session.commit()

        flash('החשבון הופעל בהצלחה! ניתן להתחבר', 'success')
        return redirect(url_for('auth.login'))

    return render_template('auth/accept_invite.html', user=user)
