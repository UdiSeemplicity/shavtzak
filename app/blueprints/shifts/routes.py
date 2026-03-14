from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
from app.blueprints.shifts import shifts_bp
from app.extensions import db
from app.models.shift import ShiftTemplate, Shift
from app.models.post import Post, REQUIREMENT_ROLE_LABELS
from app.models.role import get_role_labels
from app.services.audit import log_action
from datetime import time


@shifts_bp.before_request
@login_required
def require_admin():
    # Shift detail page is viewable by all logged-in users
    # Templates management is admin-only
    if request.endpoint == 'shifts.shift_detail':
        return  # allow all logged-in users
    if not current_user.is_admin:
        abort(403)


@shifts_bp.route('/templates')
def list_templates():
    templates = ShiftTemplate.query.filter_by(is_active=True).join(Post).order_by(Post.name, ShiftTemplate.day_of_week, ShiftTemplate.start_hour).all()
    posts = Post.query.filter_by(is_active=True).order_by(Post.name).all()
    return render_template('shifts/templates.html', templates=templates, posts=posts)


@shifts_bp.route('/templates/new', methods=['POST'])
def new_template():
    days = request.form.getlist('days')
    if not days:
        flash('יש לבחור לפחות יום אחד', 'error')
        return redirect(url_for('shifts.list_templates'))

    post_id = int(request.form['post_id'])
    start_hour = time.fromisoformat(request.form['start_hour'])
    end_hour = time.fromisoformat(request.form['end_hour'])
    shift_type = request.form['shift_type']

    for day in days:
        template = ShiftTemplate(
            post_id=post_id,
            day_of_week=int(day),
            start_hour=start_hour,
            end_hour=end_hour,
            shift_type=shift_type,
        )
        db.session.add(template)

    post = Post.query.get(post_id)
    log_action('template.create', 'shift_template', None,
               f'נוספו {len(days)} תבניות לעמדה {post.name if post else post_id}')
    db.session.commit()
    flash(f'נוספו {len(days)} תבניות משמרת', 'success')
    return redirect(url_for('shifts.list_templates'))


@shifts_bp.route('/templates/<int:template_id>/delete', methods=['POST'])
def delete_template(template_id):
    template = ShiftTemplate.query.get_or_404(template_id)
    template.is_active = False
    log_action('template.delete', 'shift_template', template.id,
               f'הסרת תבנית של {template.post.name}')
    db.session.commit()
    flash('תבנית משמרת הוסרה', 'success')
    return redirect(url_for('shifts.list_templates'))


@shifts_bp.route('/templates/<int:template_id>/edit', methods=['POST'])
def edit_template(template_id):
    template = ShiftTemplate.query.get_or_404(template_id)
    start_hour = time.fromisoformat(request.form['start_hour'])
    end_hour = time.fromisoformat(request.form['end_hour'])
    apply_all = request.form.get('apply_all_post')

    if apply_all:
        # Update all active templates for this post with the same shift_type
        templates = ShiftTemplate.query.filter_by(
            post_id=template.post_id,
            shift_type=template.shift_type,
            is_active=True,
        ).all()
        for t in templates:
            t.start_hour = start_hour
            t.end_hour = end_hour
        log_action('template.edit', 'shift_template', template.id,
                   f'עדכון {len(templates)} תבניות של {template.post.name}')
        db.session.commit()
        flash(f'עודכנו {len(templates)} תבניות של {template.post.name}', 'success')
    else:
        template.start_hour = start_hour
        template.end_hour = end_hour
        log_action('template.edit', 'shift_template', template.id,
                   f'עדכון תבנית של {template.post.name}')
        db.session.commit()
        flash('תבנית עודכנה', 'success')

    return redirect(url_for('shifts.list_templates'))


@shifts_bp.route('/<int:shift_id>')
def shift_detail(shift_id):
    shift = Shift.query.get_or_404(shift_id)
    role_labels = get_role_labels(current_user.mahlaka_id)
    return render_template('shifts/detail.html', shift=shift,
                           role_labels=role_labels,
                           requirement_role_labels=REQUIREMENT_ROLE_LABELS)
