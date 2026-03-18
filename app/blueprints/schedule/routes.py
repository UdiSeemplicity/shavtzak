from flask import render_template, request, redirect, url_for, flash
from flask_login import login_required
from app.auth_utils import admin_required
from app.blueprints.schedule import schedule_bp
from app.extensions import db
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.post import Post, PostRoleRequirement
from app.models.soldier import Soldier, SoldierHomeLeave
from app.models.snapshot import WeekSnapshot
from app.services.schedule_generator import generate_week_shifts
from app.services.assignment_engine import assign_week
from app.models.mahlaka_config import get_config
from app.services.audit import log_action
from flask_login import current_user
from datetime import date, datetime, time, timedelta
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
            schedule_grid[post_id][d].sort(key=lambda s: s.start_time.time())

    # Latest snapshot for this week (for restore button)
    latest_snapshot = WeekSnapshot.query.filter_by(
        week_start=week_start
    ).order_by(WeekSnapshot.created_at.desc()).first()

    # Check for pending draft approval
    draft_snapshot = WeekSnapshot.query.filter_by(
        week_start=week_start,
        pending_approval=True,
    ).first()

    # If a draft exists but current user is NOT the generator,
    # hide draft assignments and the approval banner.
    hide_drafts = False
    if draft_snapshot and draft_snapshot.generated_by_id != current_user.id:
        hide_drafts = True
        draft_snapshot = None  # hide banner from template

    if hide_drafts:
        # Strip draft assignments from each shift so non-generators
        # see only the pre-generation state.
        for shift in shifts:
            shift.assignments = [
                a for a in shift.assignments if not a.is_draft
            ]

    # Per-day soldier availability stats
    all_soldiers = Soldier.query.filter_by(is_active=True).all()
    all_soldier_ids = {s.id for s in all_soldiers}
    total_active = len(all_soldiers)

    # Single query: all home leaves overlapping this week
    week_leaves = SoldierHomeLeave.query.filter(
        SoldierHomeLeave.start_time < datetime.combine(week_end, time.min),
        SoldierHomeLeave.end_time > datetime.combine(week_start, time.min),
    ).all()

    day_stats = []
    for d in days:
        # Point-in-time check at 14:00 — gives an accurate snapshot of who's
        # actually at home vs. at base, avoiding double-counting soldiers who
        # return or leave during the day.
        check_time = datetime.combine(d, time(14, 0))

        at_home_ids = {l.soldier_id for l in week_leaves
                       if l.start_time <= check_time and l.end_time > check_time
                       and l.soldier_id in all_soldier_ids}

        at_home_names = sorted(s.full_name for s in all_soldiers if s.id in at_home_ids)
        at_base_names = sorted(s.full_name for s in all_soldiers if s.id not in at_home_ids)
        available_names = sorted(s.full_name for s in all_soldiers
                                 if s.id not in at_home_ids and s.is_available)

        day_stats.append({
            'at_home': len(at_home_names),
            'at_base': len(at_base_names),
            'available': len(available_names),
            'at_home_names': ', '.join(at_home_names),
            'at_base_names': ', '.join(at_base_names),
            'available_names': ', '.join(available_names),
        })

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
                           latest_snapshot=latest_snapshot,
                           draft_snapshot=draft_snapshot,
                           day_stats=day_stats)


@schedule_bp.route('/generate', methods=['POST'])
@admin_required
def generate():
    week_param = request.form.get('week_start')
    week_start = date.fromisoformat(week_param)

    # Optional filters
    post_id_raw = request.form.get('post_id', '')
    post_id = int(post_id_raw) if post_id_raw and post_id_raw != 'all' else None

    selected_dates = request.form.getlist('dates')
    target_dates = [date.fromisoformat(d) for d in selected_dates] if selected_dates else None

    # Auto-backup before generating
    WeekSnapshot.save_snapshot(week_start, 'generate')

    count = generate_week_shifts(week_start, post_id=post_id,
                                 target_dates=target_dates)
    log_action('schedule.generate', 'schedule', None,
               f'יצירת {count} משמרות לשבוע {week_start.isoformat()}')
    flash(f'נוצרו {count} משמרות (גיבוי נשמר)', 'success')
    return redirect(url_for('schedule.weekly_view', week=week_start.isoformat()))


@schedule_bp.route('/auto-assign', methods=['POST'])
@admin_required
def auto_assign():
    week_param = request.form.get('week_start')
    week_start = date.fromisoformat(week_param)

    # Optional filters
    date_from_str = request.form.get('date_from')
    date_to_str = request.form.get('date_to')
    time_from_str = request.form.get('time_from')
    time_to_str = request.form.get('time_to')
    post_ids = request.form.getlist('post_ids', type=int)

    date_from = date.fromisoformat(date_from_str) if date_from_str else None
    date_to = date.fromisoformat(date_to_str) if date_to_str else None
    time_from = time.fromisoformat(time_from_str) if time_from_str else None
    time_to = time.fromisoformat(time_to_str) if time_to_str else None
    post_ids = post_ids or None
    algorithm = request.form.get('algorithm', 'v3')

    # Save backup snapshot marked as pending approval (draft)
    snapshot = WeekSnapshot.save_snapshot(week_start, 'auto_assign')
    snapshot.pending_approval = True
    snapshot.generated_by_id = current_user.id
    db.session.commit()

    result = assign_week(week_start, date_from=date_from, date_to=date_to,
                         post_ids=post_ids, time_from=time_from, time_to=time_to,
                         mahlaka_id=current_user.mahlaka_id, algorithm=algorithm)

    # Mark newly created auto-assignments as draft (private to generator)
    week_end = week_start + timedelta(days=7)
    ShiftAssignment.query.filter(
        ShiftAssignment.shift_id.in_(
            db.session.query(Shift.id).filter(
                Shift.date >= week_start,
                Shift.date < week_end,
            )
        ),
        ShiftAssignment.assigned_by == 'auto',
        ShiftAssignment.assigned_at >= snapshot.created_at,
    ).update({ShiftAssignment.is_draft: True}, synchronize_session='fetch')
    db.session.commit()

    log_action('schedule.auto_assign', 'schedule', None,
               f'שיבוץ אוטומטי לשבוע {week_start.isoformat()}: {result.assigned_count} שובצו, {result.unassigned_count} לא שובצו')
    flash(f'טיוטת שיבוץ: {result.assigned_count} שובצו, {result.unassigned_count} לא שובצו — ממתין לאישור', 'info')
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

    log_action('schedule.clear', 'schedule', None,
               f'מחיקת {count} משמרות מהשבוע {week_start.isoformat()}')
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
    log_action('schedule.restore', 'schedule', snapshot_id,
               f'שחזור {count} משמרות מגיבוי')
    flash(f'שוחזרו {count} משמרות מגיבוי', 'success')
    return redirect(url_for('schedule.weekly_view', week=snapshot.week_start.isoformat()))


@schedule_bp.route('/approve-draft', methods=['POST'])
@admin_required
def approve_draft():
    """Approve a pending auto-assign draft — assignments become live."""
    snapshot_id = request.form.get('snapshot_id', type=int)
    snapshot = WeekSnapshot.query.get_or_404(snapshot_id)
    snapshot.pending_approval = False

    # Publish all draft assignments for this week
    week_end = snapshot.week_start + timedelta(days=7)
    ShiftAssignment.query.filter(
        ShiftAssignment.shift_id.in_(
            db.session.query(Shift.id).filter(
                Shift.date >= snapshot.week_start,
                Shift.date < week_end,
            )
        ),
        ShiftAssignment.is_draft == True,  # noqa: E712
    ).update({ShiftAssignment.is_draft: False}, synchronize_session='fetch')

    log_action('schedule.approve', 'schedule', snapshot_id,
               f'אישור שיבוץ לשבוע {snapshot.week_start.isoformat()}')
    db.session.commit()
    flash('השיבוץ אושר ופורסם', 'success')
    return redirect(url_for('schedule.weekly_view', week=snapshot.week_start.isoformat()))


@schedule_bp.route('/reject-draft', methods=['POST'])
@admin_required
def reject_draft():
    """Reject a pending auto-assign draft — restore to pre-assign state."""
    snapshot_id = request.form.get('snapshot_id', type=int)
    snapshot = WeekSnapshot.query.get_or_404(snapshot_id)
    week_iso = snapshot.week_start.isoformat()
    WeekSnapshot.restore_snapshot(snapshot.id)
    snapshot.pending_approval = False
    log_action('schedule.reject', 'schedule', snapshot_id,
               f'דחיית שיבוץ לשבוע {snapshot.week_start.isoformat()}')
    db.session.commit()
    flash('השיבוץ נדחה — השבוע שוחזר למצב הקודם', 'warning')
    return redirect(url_for('schedule.weekly_view', week=week_iso))


@schedule_bp.route('/summary')
@admin_required
def weekly_summary():
    """Weekly assignment summary — admin only."""
    cfg = get_config(current_user.mahlaka_id)
    week_param = request.args.get('week')
    if week_param:
        week_start = date.fromisoformat(week_param)
    else:
        week_start = get_week_start(date.today())

    week_end = week_start + timedelta(days=7)
    prev_week = week_start - timedelta(days=7)
    next_week = week_start + timedelta(days=7)

    days = [week_start + timedelta(days=i) for i in range(7)]
    day_names_map = ['ראשון', 'שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת']

    # --- All shifts ---
    shifts = Shift.query.filter(
        Shift.date >= week_start, Shift.date < week_end
    ).order_by(Shift.start_time).all()

    total_shifts = len(shifts)
    by_type = {}
    for s in shifts:
        by_type[s.shift_type] = by_type.get(s.shift_type, 0) + 1
    total_assignments = ShiftAssignment.query.join(Shift).filter(
        Shift.date >= week_start, Shift.date < week_end,
        ShiftAssignment.status == 'assigned',
    ).count()

    # --- Under-staffed ---
    under_staffed = []
    for s in shifts:
        asg_count = ShiftAssignment.query.filter_by(shift_id=s.id, status='assigned').count()
        if s.shift_type == 'patrol' and s.post.role_requirements:
            needed = sum(r.count for r in PostRoleRequirement.query.filter_by(post_id=s.post_id).all())
        else:
            needed = s.post.soldiers_required
        if asg_count < needed:
            under_staffed.append({
                'post': s.post.name,
                'date': s.date,
                'time': f"{s.start_time.strftime('%H:%M')}-{s.end_time.strftime('%H:%M')}",
                'type': s.shift_type,
                'assigned': asg_count,
                'needed': needed,
            })

    # --- Daily coverage ---
    daily_coverage = []
    for i in range(7):
        d = week_start + timedelta(days=i)
        day_shifts = [s for s in shifts if s.date == d and s.shift_type != 'standby']
        total_slots = 0
        filled_slots = 0
        for s in day_shifts:
            if s.shift_type == 'patrol' and s.post.role_requirements:
                need = sum(r.count for r in PostRoleRequirement.query.filter_by(post_id=s.post_id).all())
            else:
                need = s.post.soldiers_required
            asg = ShiftAssignment.query.filter_by(shift_id=s.id, status='assigned').count()
            total_slots += need
            filled_slots += min(asg, need)
        daily_coverage.append({
            'day_name': day_names_map[i],
            'date': d,
            'filled': filled_slots,
            'total': total_slots,
            'full': filled_slots == total_slots,
        })

    # --- Workload per soldier ---
    all_soldiers = Soldier.query.filter_by(is_active=True).all()
    available = [s for s in all_soldiers if s.is_available and not s.is_at_home]
    at_home = [s for s in all_soldiers if s.is_at_home]
    unavail_soldiers = [s for s in all_soldiers if not s.is_available and not s.is_at_home]

    soldier_stats = []
    shift_counts_excl_sambatz = []
    for sol in sorted(available, key=lambda x: x.role):
        assgn = ShiftAssignment.query.join(Shift).filter(
            ShiftAssignment.soldier_id == sol.id,
            ShiftAssignment.status == 'assigned',
            Shift.date >= week_start, Shift.date < week_end,
            Shift.shift_type != 'standby',
        ).all()
        count = len(assgn)
        posts = {}
        for a in assgn:
            pname = a.shift.post.name
            posts[pname] = posts.get(pname, 0) + 1
        max_post_count = max(posts.values()) if posts else 0
        concentration = round(max_post_count / max(count, 1) * 100)

        soldier_stats.append({
            'name': f"{sol.first_name} {sol.last_name}",
            'role': sol.role,
            'shift_count': count,
            'posts': posts,
            'concentration': concentration,
        })
        if sol.role != 'sambatz':
            shift_counts_excl_sambatz.append(count)

    avg_shifts = round(sum(shift_counts_excl_sambatz) / max(len(shift_counts_excl_sambatz), 1), 1)
    min_shifts = min(shift_counts_excl_sambatz) if shift_counts_excl_sambatz else 0
    max_shifts = max(shift_counts_excl_sambatz) if shift_counts_excl_sambatz else 0

    # --- Rest violations (dynamic: rest needed = previous shift duration) ---
    rest_violations = []
    for sol in available:
        assgn = ShiftAssignment.query.join(Shift).filter(
            ShiftAssignment.soldier_id == sol.id,
            ShiftAssignment.status == 'assigned',
            Shift.date >= week_start, Shift.date < week_end,
        ).order_by(Shift.start_time).all()
        last_non_standby_duration = None
        for i in range(len(assgn)):
            s = assgn[i].shift
            if s.shift_type == 'standby':
                # Standby is rest — clears required rest
                last_non_standby_duration = None
                continue
            if last_non_standby_duration is not None and i > 0:
                # Find rest gap from previous non-standby shift
                prev_end = None
                for j in range(i - 1, -1, -1):
                    if assgn[j].shift.shift_type != 'standby':
                        prev_end = assgn[j].shift.end_time
                        break
                if prev_end:
                    rest_hours = (s.start_time - prev_end).total_seconds() / 3600
                    required_rest = last_non_standby_duration
                    if rest_hours < required_rest:
                        rest_violations.append({
                            'name': f"{sol.first_name} {sol.last_name}",
                            'rest_hours': round(rest_hours, 1),
                            'required_rest': round(required_rest, 1),
                            'from_post': assgn[j].shift.post.name,
                            'from_end': prev_end.strftime('%d/%m %H:%M'),
                            'to_post': s.post.name,
                            'to_start': s.start_time.strftime('%d/%m %H:%M'),
                        })
            # Track this shift's duration for next iteration
            last_non_standby_duration = (s.end_time - s.start_time).total_seconds() / 3600

    # --- Patrol role check ---
    patrol_issues = []
    for s in shifts:
        if s.shift_type != 'patrol':
            continue
        assgn = ShiftAssignment.query.filter_by(shift_id=s.id, status='assigned').all()
        roles = [a.soldier.role for a in assgn]
        has_driver = any(r == 'driver' for r in roles)
        has_cmd = any(r in ('commander', 'officer') for r in roles)
        if not has_driver or not has_cmd:
            missing = []
            if not has_driver:
                missing.append('נהג')
            if not has_cmd:
                missing.append('מפקד')
            patrol_issues.append({
                'date': s.date,
                'time': f"{s.start_time.strftime('%H:%M')}-{s.end_time.strftime('%H:%M')}",
                'missing': ', '.join(missing),
            })

    # --- Recommendations ---
    recommendations = []

    if under_staffed:
        recommendations.append({
            'type': 'error',
            'text': f'{len(under_staffed)} משמרות לא מאוישות במלואן — יש להשלים שיבוץ ידני או להריץ שיבוץ אוטומטי',
        })

    if patrol_issues:
        recommendations.append({
            'type': 'error',
            'text': f'{len(patrol_issues)} סיורים חסרי נהג או מפקד — לא ניתן לצאת לסיור ללא צוות מלא',
        })

    if rest_violations:
        recommendations.append({
            'type': 'warning',
            'text': f'{len(rest_violations)} הפרות מנוחה (פחות ממשך המשמרת הקודמת) — מומלץ לבדוק ולהחליף ידנית',
        })

    if max_shifts - min_shifts > cfg.imbalance_threshold and shift_counts_excl_sambatz:
        recommendations.append({
            'type': 'warning',
            'text': f'פער עומסים: {min_shifts}-{max_shifts} משמרות — מומלץ לאזן ידנית',
        })

    high_conc = [s for s in soldier_stats if s['concentration'] >= cfg.concentration_threshold and s['role'] != 'sambatz']
    if high_conc:
        names = ', '.join([s['name'] for s in high_conc])
        recommendations.append({
            'type': 'warning',
            'text': f'ריכוז עמדה גבוה ({", ".join([s["name"] for s in high_conc])}) — מומלץ לגוון שיבוצים',
        })

    roles_available = {}
    for s in available:
        roles_available[s.role] = roles_available.get(s.role, 0) + 1

    if roles_available.get('sambatz', 0) <= 1:
        recommendations.append({
            'type': 'info',
            'text': f'רק {roles_available.get("sambatz", 0)} סמב"צ זמין — עומס גבוה על תפקיד זה',
        })

    soldier_count = roles_available.get('soldier', 0)
    posts_active = Post.query.filter_by(is_active=True, post_type='patrol').all()
    patrol_soldier_slots = 0
    for p in posts_active:
        reqs = PostRoleRequirement.query.filter_by(post_id=p.id, role='soldier').all()
        patrol_soldier_slots += sum(r.count for r in reqs)
    daily_soldier_need = patrol_soldier_slots * 3  # ~3 shifts/day
    if soldier_count < daily_soldier_need:
        recommendations.append({
            'type': 'warning',
            'text': f'חוסר בחיילים בתפקיד soldier: {soldier_count} זמינים ל-{daily_soldier_need} מקומות סיור ביום',
        })

    if at_home:
        names = ', '.join([f"{s.first_name} {s.last_name}" for s in at_home])
        recommendations.append({
            'type': 'info',
            'text': f'{len(at_home)} חיילים בבית: {names}',
        })

    if not under_staffed and not patrol_issues and not rest_violations and not high_conc:
        recommendations.append({
            'type': 'success',
            'text': 'השיבוץ תקין — כל העמדות מאוישות, ללא הפרות מנוחה, גיוון טוב',
        })

    return render_template('schedule/summary.html',
                           week_start=week_start,
                           prev_week=prev_week,
                           next_week=next_week,
                           total_shifts=total_shifts,
                           by_type=by_type,
                           total_assignments=total_assignments,
                           under_staffed=under_staffed,
                           daily_coverage=daily_coverage,
                           soldier_stats=soldier_stats,
                           avg_shifts=avg_shifts,
                           min_shifts=min_shifts,
                           max_shifts=max_shifts,
                           rest_violations=rest_violations,
                           patrol_issues=patrol_issues,
                           recommendations=recommendations,
                           available_count=len(available),
                           at_home_count=len(at_home),
                           unavail_count=len(unavail_soldiers),
                           roles_available=roles_available)


@schedule_bp.route('/draft-summary')
@admin_required
def draft_summary():
    """Per-soldier daily guard/rest breakdown — for reviewing draft assignments."""
    week_param = request.args.get('week')
    if week_param:
        week_start = date.fromisoformat(week_param)
    else:
        week_start = get_week_start(date.today())

    week_end = week_start + timedelta(days=7)
    days = [week_start + timedelta(days=i) for i in range(7)]
    day_names = ['ראשון', 'שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת']

    all_soldiers = Soldier.query.filter_by(is_active=True).all()
    available = [s for s in all_soldiers if s.is_available and not s.is_at_home]

    daily_soldier_stats = []
    for sol in sorted(available, key=lambda x: x.role):
        days_data = []
        for d in days:
            day_assgn = ShiftAssignment.query.join(Shift).filter(
                ShiftAssignment.soldier_id == sol.id,
                ShiftAssignment.status == 'assigned',
                Shift.date == d,
                Shift.shift_type != 'standby',
            ).all()
            guard_hours = sum(
                (a.shift.end_time - a.shift.start_time).total_seconds() / 3600
                for a in day_assgn
            )
            days_data.append({
                'guard': round(guard_hours, 1),
                'rest': round(24 - guard_hours, 1),
            })
        total_guard = sum(dd['guard'] for dd in days_data)
        total_rest = sum(dd['rest'] for dd in days_data)
        daily_soldier_stats.append({
            'name': f"{sol.first_name} {sol.last_name}",
            'role': sol.role,
            'days': days_data,
            'total_guard': round(total_guard, 1),
            'total_rest': round(total_rest, 1),
        })

    return render_template('schedule/draft_summary.html',
                           week_start=week_start,
                           days=days,
                           day_names=day_names,
                           daily_soldier_stats=daily_soldier_stats)
