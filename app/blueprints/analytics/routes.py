from flask import render_template, request
from flask_login import login_required, current_user
from app.blueprints.analytics import analytics_bp
from app.extensions import db
from app.models.soldier import Soldier
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.post import Post
from app.models.role import get_role_labels
from datetime import datetime, timedelta


@analytics_bp.before_request
@login_required
def require_login():
    pass


@analytics_bp.route('/')
def overview():
    """Main analytics dashboard with soldier stats."""
    # Date range filter
    range_param = request.args.get('range', '30')  # days
    if range_param == 'all':
        date_from = None
    else:
        days = int(range_param)
        date_from = datetime.now() - timedelta(days=days)

    soldiers = Soldier.query.filter_by(is_active=True).order_by(Soldier.last_name).all()

    # Build stats per soldier
    soldier_stats = []
    for s in soldiers:
        query = db.session.query(ShiftAssignment).join(Shift).filter(
            ShiftAssignment.soldier_id == s.id,
            ShiftAssignment.status == 'assigned',
        )
        if date_from:
            query = query.filter(Shift.start_time >= date_from)

        assignments = query.all()

        total_hours = 0
        guard_hours = 0
        patrol_hours = 0
        standby_hours = 0
        night_count = 0
        post_hours = {}  # post_name -> hours

        for a in assignments:
            shift = a.shift
            duration = (shift.end_time - shift.start_time).total_seconds() / 3600
            total_hours += duration

            if shift.shift_type == 'guard':
                guard_hours += duration
            elif shift.shift_type == 'patrol':
                patrol_hours += duration
            elif shift.shift_type == 'standby':
                standby_hours += duration

            if shift.is_night_shift:
                night_count += 1

            post_name = shift.post.name if shift.post else 'לא ידוע'
            post_hours[post_name] = post_hours.get(post_name, 0) + duration

        total_shifts = len(assignments)

        soldier_stats.append({
            'soldier': s,
            'total_hours': round(total_hours, 1),
            'total_shifts': total_shifts,
            'guard_hours': round(guard_hours, 1),
            'patrol_hours': round(patrol_hours, 1),
            'standby_hours': round(standby_hours, 1),
            'night_count': night_count,
            'post_hours': post_hours,
        })

    # Sort by total hours desc
    soldier_stats.sort(key=lambda x: x['total_hours'], reverse=True)

    # Pre-compute bar width percentages
    max_hours = soldier_stats[0]['total_hours'] if soldier_stats and soldier_stats[0]['total_hours'] > 0 else 1
    for ss in soldier_stats:
        pct = ss['total_hours'] / max_hours * 100
        ss['bar_pct'] = round(min(pct, 100))

    # Summary totals
    total_all_hours = sum(s['total_hours'] for s in soldier_stats)
    total_all_shifts = sum(s['total_shifts'] for s in soldier_stats)
    avg_hours = round(total_all_hours / len(soldier_stats), 1) if soldier_stats else 0

    # At-home soldiers count
    at_home_count = sum(1 for s in soldiers if s.is_at_home)
    unavailable_count = sum(1 for s in soldiers if not s.is_available)

    # Post distribution – sorted list of (name, hours, bar_pct)
    post_stats_dict = {}
    for ss in soldier_stats:
        for pname, hrs in ss['post_hours'].items():
            post_stats_dict[pname] = post_stats_dict.get(pname, 0) + hrs

    post_stats = []
    if post_stats_dict:
        max_post_hours = max(post_stats_dict.values())
        if max_post_hours == 0:
            max_post_hours = 1
        for k, v in sorted(post_stats_dict.items(), key=lambda x: x[1], reverse=True):
            post_stats.append({
                'name': k,
                'hours': round(v, 1),
                'bar_pct': round(v / max_post_hours * 100),
            })

    role_labels = get_role_labels(current_user.mahlaka_id)
    return render_template('analytics/overview.html',
                           soldier_stats=soldier_stats,
                           total_all_hours=total_all_hours,
                           total_all_shifts=total_all_shifts,
                           avg_hours=avg_hours,
                           at_home_count=at_home_count,
                           unavailable_count=unavailable_count,
                           active_count=len(soldiers),
                           post_stats=post_stats,
                           range_param=range_param,
                           role_labels=role_labels)


@analytics_bp.route('/soldier/<int:soldier_id>')
def soldier_detail(soldier_id):
    """Drill-down analytics for a single soldier."""
    soldier = Soldier.query.get_or_404(soldier_id)

    range_param = request.args.get('range', '30')
    if range_param == 'all':
        date_from = None
    else:
        days = int(range_param)
        date_from = datetime.now() - timedelta(days=days)

    query = db.session.query(ShiftAssignment).join(Shift).filter(
        ShiftAssignment.soldier_id == soldier.id,
        ShiftAssignment.status == 'assigned',
    )
    if date_from:
        query = query.filter(Shift.start_time >= date_from)

    assignments = query.order_by(Shift.start_time.desc()).all()

    total_hours = 0
    guard_hours = 0
    patrol_hours = 0
    standby_hours = 0
    night_count = 0
    post_hours_dict = {}
    shift_list = []

    for a in assignments:
        shift = a.shift
        duration = (shift.end_time - shift.start_time).total_seconds() / 3600
        total_hours += duration

        if shift.shift_type == 'guard':
            guard_hours += duration
        elif shift.shift_type == 'patrol':
            patrol_hours += duration
        elif shift.shift_type == 'standby':
            standby_hours += duration

        if shift.is_night_shift:
            night_count += 1

        post_name = shift.post.name if shift.post else 'לא ידוע'
        post_hours_dict[post_name] = post_hours_dict.get(post_name, 0) + duration

        type_label = 'שמירה' if shift.shift_type == 'guard' else ('סיור' if shift.shift_type == 'patrol' else 'כוננות')
        shift_list.append({
            'date': shift.date.strftime('%d/%m/%Y'),
            'post': post_name,
            'type': type_label,
            'time': shift.start_time.strftime('%H:%M') + ' - ' + shift.end_time.strftime('%H:%M'),
            'hours': round(duration, 1),
            'is_night': shift.is_night_shift,
            'assigned_by': 'אוטומטי' if a.assigned_by == 'auto' else 'ידני',
        })

    total_hours = round(total_hours, 1)
    guard_hours = round(guard_hours, 1)
    patrol_hours = round(patrol_hours, 1)
    standby_hours = round(standby_hours, 1)

    # Type breakdown percentages
    guard_pct = round(guard_hours / total_hours * 100) if total_hours > 0 else 0
    patrol_pct = round(patrol_hours / total_hours * 100) if total_hours > 0 else 0
    standby_pct = round(standby_hours / total_hours * 100) if total_hours > 0 else 0

    # Post hours sorted with bar percentages
    post_hours = []
    if post_hours_dict:
        max_ph = max(post_hours_dict.values())
        if max_ph == 0:
            max_ph = 1
        for k, v in sorted(post_hours_dict.items(), key=lambda x: x[1], reverse=True):
            post_hours.append({
                'name': k,
                'hours': round(v, 1),
                'bar_pct': round(v / max_ph * 100),
            })

    role_labels = get_role_labels(current_user.mahlaka_id)
    return render_template('analytics/soldier_detail.html',
                           soldier=soldier,
                           total_hours=total_hours,
                           total_shifts=len(assignments),
                           guard_hours=guard_hours,
                           patrol_hours=patrol_hours,
                           standby_hours=standby_hours,
                           guard_pct=guard_pct,
                           patrol_pct=patrol_pct,
                           standby_pct=standby_pct,
                           night_count=night_count,
                           post_hours=post_hours,
                           shift_list=shift_list,
                           range_param=range_param,
                           role_labels=role_labels)
