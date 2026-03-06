from flask import render_template, request, redirect, url_for, flash
from flask_login import login_required
from app.auth_utils import admin_required
from app.blueprints.schedule import schedule_bp
from app.extensions import db
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.post import Post
from app.models.snapshot import WeekSnapshot
from app.services.schedule_generator import generate_week_shifts
from app.services.assignment_engine import assign_week
from datetime import date, datetime, timedelta
from collections import defaultdict


@schedule_bp.before_request
@login_required
def require_login():
    pass


def get_week_start(d):
    """Get Sunday of the week (Israeli week starts on Sunday)."""
    days_since_sunday = (d.weekday() + 1) % 7
    return d - timedelta(days=days_since_sunday)


@schedule_bp.route('/')
def weekly_view():
    week_param = request.args.get('week')
    if week_param:
        week_start = date.fromisoformat(week_param)
    else:
        week_start = get_week_start(date.today())

    week_end = week_start + timedelta(days=7)
    prev_week = week_start - timedelta(days=7)
    next_week = week_start + timedelta(days=7)

    days = [week_start + timedelta(days=i) for i in range(7)]
    day_names = ['ראשון', 'שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת']

    posts = Post.query.filter_by(is_active=True).order_by(Post.post_type, Post.name).all()

    shifts = Shift.query.filter(
        Shift.date >= week_start,
        Shift.date < week_end
    ).order_by(Shift.start_time).all()

    # Build grid: schedule_grid[post_id][date] = [shifts], sorted by start_time
    schedule_grid = defaultdict(lambda: defaultdict(list))
    for shift in shifts:
        schedule_grid[shift.post_id][shift.date].append(shift)
    for post_id in schedule_grid:
        for d in schedule_grid[post_id]:
            schedule_grid[post_id][d].sort(key=lambda s: s.start_time)

    # Latest snapshot for this week (for restore button)
    latest_snapshot = WeekSnapshot.query.filter_by(
        week_start=week_start
    ).order_by(WeekSnapshot.created_at.desc()).first()

    return render_template('schedule/weekly.html',
                           days=days,
                           day_names=day_names,
                           posts=posts,
                           schedule_grid=schedule_grid,
                           week_start=week_start,
                           prev_week=prev_week,
                           next_week=next_week,
                           today=date.today(),
                           now=datetime.now(),
                           latest_snapshot=latest_snapshot)


@schedule_bp.route('/generate', methods=['POST'])
@admin_required
def generate():
    week_param = request.form.get('week_start')
    week_start = date.fromisoformat(week_param)

    # Auto-backup before generating
    WeekSnapshot.save_snapshot(week_start, 'generate')

    count = generate_week_shifts(week_start)
    flash(f'נוצרו {count} משמרות לשבוע (גיבוי נשמר)', 'success')
    return redirect(url_for('schedule.weekly_view', week=week_start.isoformat()))


@schedule_bp.route('/auto-assign', methods=['POST'])
@admin_required
def auto_assign():
    week_param = request.form.get('week_start')
    week_start = date.fromisoformat(week_param)

    # Auto-backup before assigning
    WeekSnapshot.save_snapshot(week_start, 'auto_assign')

    result = assign_week(week_start)
    flash(f'שובצו {result.assigned_count} משמרות, {result.unassigned_count} לא שובצו (גיבוי נשמר)', 'success')
    return redirect(url_for('schedule.weekly_view', week=week_start.isoformat()))


@schedule_bp.route('/clear-week', methods=['POST'])
@admin_required
def clear_week():
    week_param = request.form.get('week_start')
    week_start = date.fromisoformat(week_param)
    week_end = week_start + timedelta(days=7)

    # Auto-backup before clearing
    WeekSnapshot.save_snapshot(week_start, 'clear')

    # Delete standby shifts first (FK references patrol shifts)
    standby_shifts = Shift.query.filter(
        Shift.date >= week_start,
        Shift.date < week_end,
        Shift.shift_type == 'standby',
    ).all()
    for shift in standby_shifts:
        ShiftAssignment.query.filter_by(shift_id=shift.id).delete()
        db.session.delete(shift)

    # Then delete all remaining shifts
    remaining_shifts = Shift.query.filter(
        Shift.date >= week_start,
        Shift.date < week_end,
    ).all()
    count = len(remaining_shifts) + len(standby_shifts)
    for shift in remaining_shifts:
        ShiftAssignment.query.filter_by(shift_id=shift.id).delete()
        db.session.delete(shift)

    db.session.commit()
    flash(f'נמחקו {count} משמרות מהשבוע (גיבוי נשמר)', 'success')
    return redirect(url_for('schedule.weekly_view', week=week_start.isoformat()))


@schedule_bp.route('/restore', methods=['POST'])
@admin_required
def restore():
    snapshot_id = request.form.get('snapshot_id', type=int)
    snapshot = WeekSnapshot.query.get(snapshot_id)
    if not snapshot:
        flash('גיבוי לא נמצא', 'error')
        return redirect(url_for('schedule.weekly_view'))

    count = WeekSnapshot.restore_snapshot(snapshot_id)
    flash(f'שוחזרו {count} משמרות מגיבוי', 'success')
    return redirect(url_for('schedule.weekly_view', week=snapshot.week_start.isoformat()))
