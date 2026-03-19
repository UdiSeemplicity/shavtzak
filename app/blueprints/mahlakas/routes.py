from datetime import datetime, timezone
from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from app.blueprints.mahlakas import mahlakas_bp
from app.extensions import db
from app.models.mahlaka import Mahlaka
from app.models.user import User
from app.models.soldier import Soldier
from app.models.site_settings import SiteSettings
from app.services.invitation import generate_invitation_token
from app.services.audit import log_action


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
    # Available soldiers for linking (active, not yet linked to any user)
    available_soldiers = Soldier.query.filter(
        Soldier.is_active == True,
        Soldier.user_id.is_(None),
    ).order_by(Soldier.last_name).all()
    site_settings = SiteSettings.get()
    return render_template('mahlakas/list.html', mahlaka=mahlaka, users=users,
                           available_soldiers=available_soldiers,
                           site_settings=site_settings)


@mahlakas_bp.route('/toggle-maintenance', methods=['POST'])
def toggle_maintenance():
    """Toggle site-wide maintenance mode. Only אודי סמואל can toggle."""
    if current_user.display_name != 'אודי סמואל':
        abort(403)
    settings = SiteSettings.get()
    settings.maintenance_mode = not settings.maintenance_mode
    action = 'הפעלת מצב תחזוקה' if settings.maintenance_mode else 'ביטול מצב תחזוקה'
    log_action('maintenance.toggle', 'site_settings', settings.id, action)
    db.session.commit()
    if settings.maintenance_mode:
        return redirect(url_for('maintenance_page'))
    flash(action, 'success')
    return redirect(url_for('mahlakas.list_mahlakas'))



@mahlakas_bp.route('/users/invite', methods=['GET', 'POST'])
def invite_user():
    """Invite a soldier to create a user account."""
    soldiers = Soldier.query.filter(
        Soldier.is_active == True,
        Soldier.user_id.is_(None),
    ).order_by(Soldier.last_name).all()

    if request.method == 'POST':
        soldier_id = request.form.get('soldier_id', type=int)
        permission_role = request.form.get('role', 'viewer')
        username = request.form.get('username', '').strip()

        soldier = Soldier.query.get_or_404(soldier_id)

        if not username:
            username = soldier.first_name.lower()

        # Check uniqueness
        existing = User.query.filter_by(username=username).first()
        if existing:
            flash(f'שם משתמש "{username}" כבר קיים במחלקה', 'error')
            return render_template('mahlakas/invite_form.html', soldiers=soldiers)

        if permission_role not in ('admin', 'viewer'):
            permission_role = 'viewer'

        # Create user with placeholder password (can't login until accepted)
        user = User(
            username=username,
            role=permission_role,
            display_name=soldier.full_name,
            mahlaka_id=current_user.mahlaka_id,
            invitation_accepted=False,
            invited_at=datetime.now(timezone.utc),
        )
        user.password_hash = ''  # placeholder — not a valid werkzeug hash
        db.session.add(user)
        db.session.flush()

        soldier.user_id = user.id
        log_action('user.invite', 'user', user.id,
                   f'הזמנת {soldier.full_name} (משתמש: {username})')
        db.session.commit()

        # Generate invitation link
        token = generate_invitation_token(user.id)
        invite_url = url_for('auth.accept_invite', token=token, _external=True)

        flash(f'חשבון נוצר עבור {soldier.full_name}', 'success')
        return render_template('mahlakas/invite_success.html',
                               soldier=soldier, invite_url=invite_url)

    return render_template('mahlakas/invite_form.html', soldiers=soldiers)


@mahlakas_bp.route('/users/<int:user_id>/resend', methods=['POST'])
def resend_invitation(user_id):
    """Generate a fresh invitation link for a pending user."""
    user = User.query.get_or_404(user_id)
    if user.invitation_accepted:
        flash('המשתמש כבר הפעיל את החשבון', 'error')
        return redirect(url_for('mahlakas.list_mahlakas'))

    soldier = user.soldier
    user.invited_at = datetime.now(timezone.utc)
    log_action('user.resend', 'user', user.id,
               f'שליחה חוזרת של הזמנה ל{user.display_name}')
    db.session.commit()

    token = generate_invitation_token(user.id)
    invite_url = url_for('auth.accept_invite', token=token, _external=True)

    soldier_name = soldier.full_name if soldier else user.display_name
    return render_template('mahlakas/invite_success.html',
                           soldier=soldier, invite_url=invite_url)


@mahlakas_bp.route('/users/<int:user_id>/link-soldier', methods=['POST'])
def link_soldier(user_id):
    """Link an existing user to a soldier."""
    user = User.query.get_or_404(user_id)
    soldier_id = request.form.get('soldier_id', type=int)

    if not soldier_id:
        flash('יש לבחור חייל', 'error')
        return redirect(url_for('mahlakas.list_mahlakas'))

    soldier = Soldier.query.get_or_404(soldier_id)

    # Make sure soldier isn't already linked
    if soldier.user_id is not None:
        flash('החייל כבר מקושר למשתמש אחר', 'error')
        return redirect(url_for('mahlakas.list_mahlakas'))

    # Make sure user isn't already linked
    if user.soldier is not None:
        flash('המשתמש כבר מקושר לחייל', 'error')
        return redirect(url_for('mahlakas.list_mahlakas'))

    soldier.user_id = user.id
    log_action('user.link_soldier', 'user', user.id,
               f'קישור {soldier.full_name} למשתמש {user.username}')
    db.session.commit()
    flash(f'החייל {soldier.full_name} קושר למשתמש {user.username}', 'success')
    return redirect(url_for('mahlakas.list_mahlakas'))


@mahlakas_bp.route('/users/<int:user_id>/unlink-soldier', methods=['POST'])
def unlink_soldier(user_id):
    """Unlink a soldier from a user."""
    user = User.query.get_or_404(user_id)

    if user.soldier is None:
        flash('המשתמש לא מקושר לחייל', 'error')
        return redirect(url_for('mahlakas.list_mahlakas'))

    soldier_name = user.soldier.full_name
    user.soldier.user_id = None
    log_action('user.unlink_soldier', 'user', user.id,
               f'ניתוק {soldier_name} מהמשתמש {user.username}')
    db.session.commit()
    flash(f'החייל {soldier_name} נותק מהמשתמש {user.username}', 'success')
    return redirect(url_for('mahlakas.list_mahlakas'))


@mahlakas_bp.route('/users/<int:user_id>/reset-password', methods=['POST'])
def reset_password(user_id):
    """Reset a user's password by generating a new invitation link."""
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        flash('לא ניתן לאפס סיסמה לעצמך', 'error')
        return redirect(url_for('mahlakas.list_mahlakas'))

    user.invitation_accepted = False
    user.invited_at = datetime.now(timezone.utc)
    log_action('user.reset_password', 'user', user.id,
               f'איפוס סיסמה למשתמש: {user.username}')
    db.session.commit()

    token = generate_invitation_token(user.id)
    invite_url = url_for('auth.accept_invite', token=token, _external=True)

    flash(f'סיסמה אופסה עבור {user.display_name}', 'success')
    return render_template('mahlakas/invite_success.html',
                           soldier=user.soldier, invite_url=invite_url)


@mahlakas_bp.route('/users/<int:user_id>/delete', methods=['POST'])
def delete_user(user_id):
    """Delete a user (cannot delete yourself)."""
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        flash('לא ניתן למחוק את עצמך', 'error')
        return redirect(url_for('mahlakas.list_mahlakas'))

    # Unlink soldier if linked
    if user.soldier:
        user.soldier.user_id = None

    username = user.username
    log_action('user.delete', 'user', user.id, f'מחיקת משתמש: {username}')
    db.session.delete(user)
    db.session.commit()
    flash(f'משתמש "{username}" נמחק', 'success')
    return redirect(url_for('mahlakas.list_mahlakas'))
