from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from app.blueprints.posts import posts_bp
from app.extensions import db
from app.models.post import Post, PostRoleRequirement, REQUIREMENT_ROLE_LABELS
from app.models.shift import Shift, ShiftTemplate
from app.models.assignment import ShiftAssignment
from app.models.role import get_roles_list
from app.services.audit import log_action
from datetime import time

ROLE_KEYS = ('driver', 'commander_officer', 'soldier')


@posts_bp.before_request
@login_required
def require_admin():
    if not current_user.is_admin:
        abort(403)


def _save_role_requirements(post):
    """Create/update role requirements for a patrol post from form data."""
    # Clear existing
    PostRoleRequirement.query.filter_by(post_id=post.id).delete()

    total = 0
    for role_key in ROLE_KEYS:
        count = int(request.form.get(f'req_{role_key}', 0))
        if count > 0:
            db.session.add(PostRoleRequirement(
                post_id=post.id, role=role_key, count=count
            ))
        total += count
    post.soldiers_required = total if total > 0 else 1


@posts_bp.route('/')
def list_posts():
    posts = Post.query.filter_by(is_active=True).order_by(Post.name).all()
    return render_template('posts/list.html', posts=posts, role_labels=REQUIREMENT_ROLE_LABELS)


def _parse_shift_settings(post):
    """Parse shift_start_time and shift_duration_hours from form."""
    start_str = request.form.get('shift_start_time', '06:00')
    post.shift_start_time = time.fromisoformat(start_str) if start_str else time(6, 0)
    post.shift_duration_hours = int(request.form.get('shift_duration_hours', 4))


@posts_bp.route('/new', methods=['GET', 'POST'])
def new_post():
    if request.method == 'POST':
        post_type = request.form['post_type']
        post = Post(
            name=request.form['name'],
            post_type=post_type,
            description=request.form.get('description', ''),
            soldiers_required=int(request.form.get('soldiers_required', 1)),
        )
        _parse_shift_settings(post)
        post.generates_standby = 'generates_standby' in request.form
        post.excluded_roles = request.form.getlist('excluded_roles')
        db.session.add(post)
        db.session.flush()  # get post.id before adding requirements

        if post_type == 'patrol':
            _save_role_requirements(post)

        log_action('post.create', 'post', post.id, f'עמדה חדשה: {post.name}')
        db.session.commit()
        flash('העמדה נוספה בהצלחה', 'success')
        return redirect(url_for('posts.list_posts'))
    roles_list = get_roles_list(current_user.mahlaka_id)
    return render_template('posts/form.html', post=None, role_req_map={},
                           available_roles=roles_list)


@posts_bp.route('/<int:post_id>/edit', methods=['GET', 'POST'])
def edit_post(post_id):
    post = Post.query.get_or_404(post_id)
    if request.method == 'POST':
        post.name = request.form['name']
        post.post_type = request.form['post_type']
        post.description = request.form.get('description', '')
        _parse_shift_settings(post)

        post.generates_standby = 'generates_standby' in request.form
        post.excluded_roles = request.form.getlist('excluded_roles')
        if post.post_type == 'patrol':
            _save_role_requirements(post)
        else:
            post.soldiers_required = int(request.form.get('soldiers_required', 1))
            post.generates_standby = False  # only patrol can generate standby
            # Clear role requirements if switching from patrol to guard
            PostRoleRequirement.query.filter_by(post_id=post.id).delete()

        log_action('post.edit', 'post', post.id, f'עריכת עמדה: {post.name}')
        db.session.commit()
        flash('העמדה עודכנה', 'success')
        return redirect(url_for('posts.list_posts'))

    role_req_map = {r.role: r.count for r in post.role_requirements}
    roles_list = get_roles_list(current_user.mahlaka_id)
    return render_template('posts/form.html', post=post, role_req_map=role_req_map,
                           available_roles=roles_list)


@posts_bp.route('/<int:post_id>/delete', methods=['POST'])
def delete_post(post_id):
    post = Post.query.get_or_404(post_id)
    post.is_active = False

    # Remove all assignments for shifts belonging to this post
    assignments = ShiftAssignment.query.join(Shift).filter(
        Shift.post_id == post_id,
    ).all()
    for assignment in assignments:
        db.session.delete(assignment)

    # Remove all shifts for this post
    shifts = Shift.query.filter_by(post_id=post_id).all()
    for shift in shifts:
        db.session.delete(shift)

    # Deactivate all templates for this post
    ShiftTemplate.query.filter_by(post_id=post_id).update({'is_active': False})

    log_action('post.delete', 'post', post.id, f'הסרת עמדה: {post.name}')
    db.session.commit()
    flash(f'העמדה הוסרה, {len(shifts)} משמרות ו-{len(assignments)} שיבוצים בוטלו', 'success')
    return redirect(url_for('posts.list_posts'))
