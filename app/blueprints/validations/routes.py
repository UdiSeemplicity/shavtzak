from flask import render_template, request, redirect, url_for, flash
from flask_login import login_required, current_user
from app.blueprints.validations import validations_bp
from app.extensions import db
from app.models.soldier import Soldier, SoldierConstraint
from app.models.shift import Shift, ShiftTemplate
from app.models.assignment import ShiftAssignment
from app.models.post import (
    Post, PostRoleRequirement,
    REQUIREMENT_ROLE_LABELS,
)
from app.models.role import Role, get_role_labels, get_roles_list, get_role_map
from app.models.mahlaka_config import get_config, DEFAULTS
from app.auth_utils import admin_required
from app.services.audit import log_action
from datetime import datetime, date, timedelta
from collections import Counter


@validations_bp.before_request
@login_required
def require_login():
    pass


@validations_bp.route('/')
@admin_required
def index():
    """Validations & logic dashboard."""
    now = datetime.now()
    today = date.today()
    week_start = today - timedelta(days=today.weekday())  # Monday
    week_end = week_start + timedelta(days=7)

    # ── Load data ──
    all_soldiers = Soldier.query.filter_by(is_active=True).all()
    available_soldiers = [s for s in all_soldiers if s.is_available and not s.is_at_home]
    active_posts = Post.query.filter_by(is_active=True).all()
    all_posts = Post.query.all()

    # Role counts among available soldiers
    role_counts = Counter(s.role for s in available_soldiers)
    all_role_counts = Counter(s.role for s in all_soldiers)

    # Post counts
    guard_posts = [p for p in active_posts if p.post_type == 'guard']
    patrol_posts = [p for p in active_posts if p.post_type == 'patrol']

    # Role requirements totals
    driver_req = sum(
        r.count for p in patrol_posts
        for r in p.role_requirements if r.role == 'driver'
    )
    commander_req = sum(
        r.count for p in patrol_posts
        for r in p.role_requirements if r.role == 'commander_officer'
    )
    total_soldiers_needed = sum(p.total_soldiers_required for p in active_posts)

    # Shift templates
    templates = ShiftTemplate.query.filter_by(is_active=True).all()
    template_count = len(templates)

    # Current week shifts
    week_shifts = Shift.query.filter(
        Shift.date >= week_start,
        Shift.date < week_end,
    ).all()

    # Active constraints
    active_constraints = SoldierConstraint.query.filter(
        SoldierConstraint.constraint_type == 'unavailable',
        SoldierConstraint.end_time > now,
        SoldierConstraint.start_time <= now,
    ).all()

    # ── Run checks ──
    checks = []

    # 1. Enough drivers
    driver_count = role_counts.get('driver', 0)
    if driver_req == 0:
        checks.append({
            'status': 'ok',
            'title': 'נהגים לסיור',
            'message': 'אין דרישות נהגים מוגדרות בעמדות',
            'detail': '',
        })
    elif driver_count >= driver_req:
        checks.append({
            'status': 'ok',
            'title': 'נהגים לסיור',
            'message': '{} נהגים זמינים מתוך {} נדרשים למשמרת'.format(driver_count, driver_req),
            'detail': '',
        })
    else:
        checks.append({
            'status': 'error',
            'title': 'חוסר בנהגים',
            'message': 'רק {} נהגים זמינים מתוך {} נדרשים למשמרת'.format(driver_count, driver_req),
            'detail': 'יש להוסיף נהגים או להפחית דרישות בעמדות סיור',
        })

    # 2. Enough commanders
    commander_count = role_counts.get('commander', 0) + role_counts.get('officer', 0)
    if commander_req == 0:
        checks.append({
            'status': 'ok',
            'title': 'מפקדים לסיור',
            'message': 'אין דרישות מפקדים מוגדרות בעמדות',
            'detail': '',
        })
    elif commander_count >= commander_req:
        checks.append({
            'status': 'ok',
            'title': 'מפקדים לסיור',
            'message': '{} מפקדים/קצינים זמינים מתוך {} נדרשים למשמרת'.format(commander_count, commander_req),
            'detail': '',
        })
    else:
        checks.append({
            'status': 'error',
            'title': 'חוסר במפקדים',
            'message': 'רק {} מפקדים/קצינים זמינים מתוך {} נדרשים למשמרת'.format(commander_count, commander_req),
            'detail': 'יש להוסיף מפקדים או להפחית דרישות בעמדות סיור',
        })

    # 3. Enough total soldiers
    available_count = len(available_soldiers)
    if available_count >= total_soldiers_needed:
        checks.append({
            'status': 'ok',
            'title': 'כוח אדם כללי',
            'message': '{} חיילים זמינים מתוך {} נדרשים למשמרת'.format(available_count, total_soldiers_needed),
            'detail': '',
        })
    else:
        checks.append({
            'status': 'warning',
            'title': 'חוסר בכוח אדם',
            'message': 'רק {} חיילים זמינים מתוך {} נדרשים למשמרת'.format(available_count, total_soldiers_needed),
            'detail': 'ייתכן שלא ניתן יהיה לשבץ את כל המשמרות',
        })

    # 4. Patrol posts without role requirements
    posts_no_reqs = [p for p in patrol_posts if not p.role_requirements]
    if posts_no_reqs:
        names = ', '.join(p.name for p in posts_no_reqs)
        checks.append({
            'status': 'warning',
            'title': 'עמדות סיור ללא דרישות תפקיד',
            'message': '{} עמדות סיור ללא הגדרת תפקידים'.format(len(posts_no_reqs)),
            'detail': names,
        })
    else:
        if patrol_posts:
            checks.append({
                'status': 'ok',
                'title': 'דרישות תפקיד בסיור',
                'message': 'כל עמדות הסיור מוגדרות עם דרישות תפקיד',
                'detail': '',
            })

    # 5. Soldiers without role
    no_role = [s for s in all_soldiers if not s.role]
    if no_role:
        names = ', '.join(s.full_name for s in no_role)
        checks.append({
            'status': 'error',
            'title': 'חיילים ללא תפקיד',
            'message': '{} חיילים פעילים ללא תפקיד מוגדר'.format(len(no_role)),
            'detail': names,
        })

    # 6. Active constraints (info)
    blocked_now = []
    for c in active_constraints:
        soldier = Soldier.query.get(c.soldier_id)
        if soldier and soldier.is_active:
            blocked_now.append(soldier.full_name)
    if blocked_now:
        checks.append({
            'status': 'info',
            'title': 'חיילים חסומים כרגע',
            'message': '{} חיילים חסומים'.format(len(blocked_now)),
            'detail': ', '.join(blocked_now),
        })

    # 7. At home (info)
    at_home = [s for s in all_soldiers if s.is_at_home]
    if at_home:
        names = ', '.join(s.full_name for s in at_home)
        checks.append({
            'status': 'info',
            'title': 'חיילים בבית',
            'message': '{} חיילים בבית (לא ישובצו)'.format(len(at_home)),
            'detail': names,
        })

    # 8. Unavailable (info)
    unavailable = [s for s in all_soldiers if not s.is_available and not s.is_at_home]
    if unavailable:
        names = ', '.join(s.full_name for s in unavailable)
        checks.append({
            'status': 'info',
            'title': 'חיילים לא זמינים',
            'message': '{} חיילים לא זמינים'.format(len(unavailable)),
            'detail': names,
        })

    # 9. Unassigned shifts this week
    unassigned_count = 0
    for shift in week_shifts:
        if shift.shift_type == 'standby':
            continue
        assigned = ShiftAssignment.query.filter_by(
            shift_id=shift.id, status='assigned'
        ).count()
        if assigned < shift.post.total_soldiers_required:
            unassigned_count += 1
    if unassigned_count > 0:
        checks.append({
            'status': 'warning',
            'title': 'משמרות לא מאוישות השבוע',
            'message': '{} משמרות ללא שיבוץ מלא'.format(unassigned_count),
            'detail': '',
        })
    elif week_shifts:
        checks.append({
            'status': 'ok',
            'title': 'שיבוץ שבועי',
            'message': 'כל המשמרות השבוע מאוישות',
            'detail': '',
        })

    # 10. Template coverage
    if active_posts:
        missing_templates = []
        for post in active_posts:
            post_templates = [t for t in templates if t.post_id == post.id]
            covered_days = set(t.day_of_week for t in post_templates)
            missing_days = set(range(7)) - covered_days
            if missing_days:
                day_names = {0: 'ב', 1: 'ג', 2: 'ד', 3: 'ה', 4: 'ו', 5: 'ש', 6: 'א'}
                missing_str = ', '.join(day_names[d] for d in sorted(missing_days))
                missing_templates.append('{} (חסר: {})'.format(post.name, missing_str))
        if missing_templates:
            checks.append({
                'status': 'warning',
                'title': 'כיסוי תבניות חלקי',
                'message': '{} עמדות עם תבניות חסרות'.format(len(missing_templates)),
                'detail': '; '.join(missing_templates),
            })
        else:
            checks.append({
                'status': 'ok',
                'title': 'כיסוי תבניות',
                'message': 'כל העמדות מכוסות ב-7 ימים',
                'detail': '',
            })

    # ── Summary stats ──
    error_count = sum(1 for c in checks if c['status'] == 'error')
    warning_count = sum(1 for c in checks if c['status'] == 'warning')
    ok_count = sum(1 for c in checks if c['status'] == 'ok')

    # ── Dynamic roles from DB ──
    dynamic_role_labels = get_role_labels(current_user.mahlaka_id)
    dynamic_role_map = get_role_map(current_user.mahlaka_id)
    roles_list = get_roles_list(current_user.mahlaka_id)

    # ── Role mapping for display ──
    role_mapping_display = []
    for req_role, soldier_roles in dynamic_role_map.items():
        role_mapping_display.append({
            'requirement': REQUIREMENT_ROLE_LABELS.get(req_role, req_role),
            'roles': ', '.join(dynamic_role_labels.get(r, r) for r in sorted(soldier_roles)),
        })

    # Per-soldier post restrictions
    restricted_soldiers = Soldier.query.filter(
        Soldier.is_active == True,
        Soldier.restricted_to_post_id.isnot(None),
    ).all()
    post_restrictions_display = []
    for s in restricted_soldiers:
        post_restrictions_display.append({
            'soldier': s.full_name,
            'post': s.restricted_to_post.name if s.restricted_to_post else '?',
        })

    post_exclusions_display = []
    for post in active_posts:
        if post.excluded_roles:
            roles_str = ', '.join(
                dynamic_role_labels.get(rk, rk) for rk in post.excluded_roles
            )
            post_exclusions_display.append({
                'role': roles_str,
                'exclusion': 'לא ב{}'.format(post.name),
            })

    # ── Scoring params (from per-mahlaka config) ──
    cfg = get_config(current_user.mahlaka_id)
    scoring_params = [
        {'name': 'minimum_rest_hours', 'value': cfg.minimum_rest_hours, 'desc': 'שעות מנוחה מינימלית בין משמרות'},
        {'name': 'history_window_days', 'value': cfg.history_window_days, 'desc': 'ימים אחורה לחישוב עומס'},
        {'name': 'weight_total_shifts', 'value': cfg.weight_total_shifts, 'desc': 'עונש לכל משמרת בהיסטוריה'},
        {'name': 'weight_type_shifts', 'value': cfg.weight_type_shifts, 'desc': 'עונש לכל משמרת מאותו סוג (שמירה/סיור)'},
        {'name': 'weight_post_repeat', 'value': cfg.weight_post_repeat, 'desc': 'עונש לכל משמרת באותה עמדה (גיוון עמדות)'},
        {'name': 'weight_post_concentration', 'value': cfg.weight_post_concentration, 'desc': 'עונש ריכוז — אחוז גבוה באותה עמדה מעלה עונש בריבוע'},
        {'name': 'weight_rest_per_hour', 'value': cfg.weight_rest_per_hour, 'desc': 'בונוס לכל שעת מנוחה (מקסימום 48 שעות)'},
        {'name': 'tiebreaker_max', 'value': cfg.tiebreaker_max, 'desc': 'גורם אקראי למניעת שוויון'},
    ]

    # Force status
    force_status = {
        'total_active': len(all_soldiers),
        'available': available_count,
        'at_home': len(at_home),
        'unavailable': len(unavailable),
        'role_counts': dict(all_role_counts),
        'guard_posts': len(guard_posts),
        'patrol_posts': len(patrol_posts),
        'template_count': template_count,
    }

    return render_template('validations/index.html',
                           checks=checks,
                           error_count=error_count,
                           warning_count=warning_count,
                           ok_count=ok_count,
                           role_mapping=role_mapping_display,
                           post_restrictions=post_restrictions_display,
                           post_exclusions=post_exclusions_display,
                           scoring_params=scoring_params,
                           config=cfg,
                           force_status=force_status,
                           role_labels=dynamic_role_labels,
                           roles_list=roles_list,
                           requirement_role_labels=REQUIREMENT_ROLE_LABELS)


@validations_bp.route('/save-settings', methods=['POST'])
@admin_required
def save_settings():
    """Save scheduling settings from the validations page."""
    cfg = get_config(current_user.mahlaka_id)
    cfg.minimum_rest_hours = int(request.form.get('minimum_rest_hours', 8))
    cfg.fallback_rest_hours = int(request.form.get('fallback_rest_hours', 6))
    cfg.fairness_window_days = int(request.form.get('fairness_window_days', 2))
    cfg.standby_counts_as_rest = 'standby_counts_as_rest' in request.form
    cfg.enable_driver_reservation = 'enable_driver_reservation' in request.form
    cfg.enable_minimum_coverage = 'enable_minimum_coverage' in request.form
    cfg.history_window_days = int(request.form.get('history_window_days', 11))
    cfg.weight_total_shifts = float(request.form.get('weight_total_shifts', 10.0))
    cfg.weight_type_shifts = float(request.form.get('weight_type_shifts', 5.0))
    cfg.weight_night_shifts = float(request.form.get('weight_night_shifts', 8.0))
    cfg.weight_rest_per_hour = float(request.form.get('weight_rest_per_hour', 0.5))
    cfg.weight_post_repeat = float(request.form.get('weight_post_repeat', 8.0))
    cfg.weight_post_concentration = float(request.form.get('weight_post_concentration', 15.0))
    cfg.weight_restricted_role = float(request.form.get('weight_restricted_role', 30.0))
    cfg.weight_tired_penalty = float(request.form.get('weight_tired_penalty', 50.0))
    cfg.tiebreaker_max = float(request.form.get('tiebreaker_max', 0.5))
    cfg.concentration_threshold = int(request.form.get('concentration_threshold', 85))
    cfg.imbalance_threshold = int(request.form.get('imbalance_threshold', 3))
    cfg.night_start_hour = int(request.form.get('night_start_hour', 23))
    cfg.night_end_hour = int(request.form.get('night_end_hour', 5))
    cfg.complaints_contact = request.form.get('complaints_contact', 'תמיר קליין').strip() or 'תמיר קליין'
    log_action('config.save', 'config', None, 'עדכון הגדרות שיבוץ')
    db.session.commit()
    flash('הגדרות שיבוץ עודכנו בהצלחה', 'success')
    return redirect(url_for('validations.index'))


@validations_bp.route('/reset-settings', methods=['POST'])
@admin_required
def reset_settings():
    """Reset scheduling settings to defaults."""
    cfg = get_config(current_user.mahlaka_id)
    for key, default_val in DEFAULTS.items():
        setattr(cfg, key, default_val)
    log_action('config.reset', 'config', None, 'איפוס הגדרות שיבוץ לברירת מחדל')
    db.session.commit()
    flash('הגדרות שיבוץ אופסו לברירת מחדל', 'success')
    return redirect(url_for('validations.index'))


@validations_bp.route('/roles/add', methods=['POST'])
@admin_required
def add_role():
    """Add a new soldier role."""
    key = request.form.get('role_key', '').strip().lower()
    label = request.form.get('role_label', '').strip()
    requirement_slot = request.form.get('requirement_slot', 'soldier')

    if not key or not label:
        flash('יש למלא מפתח ותיאור לתפקיד', 'error')
        return redirect(url_for('validations.index'))

    # Check for duplicate key
    existing = Role.query.filter_by(key=key, mahlaka_id=current_user.mahlaka_id).first()
    if existing:
        flash(f'תפקיד עם מפתח "{key}" כבר קיים', 'error')
        return redirect(url_for('validations.index'))

    role = Role(
        key=key,
        label=label,
        requirement_slot=requirement_slot,
        mahlaka_id=current_user.mahlaka_id,
    )
    db.session.add(role)
    log_action('role.add', 'role', None, f'תפקיד חדש: {label} ({key})')
    db.session.commit()
    flash(f'תפקיד "{label}" נוסף בהצלחה', 'success')
    return redirect(url_for('validations.index'))


@validations_bp.route('/roles/<int:role_id>/delete', methods=['POST'])
@admin_required
def delete_role(role_id):
    """Delete a soldier role (only if no soldiers use it)."""
    role = Role.query.get_or_404(role_id)

    # Check if any soldiers use this role
    soldiers_with_role = Soldier.query.filter_by(role=role.key, is_active=True).count()
    if soldiers_with_role > 0:
        flash(f'לא ניתן למחוק תפקיד "{role.label}" — {soldiers_with_role} חיילים משתמשים בו', 'error')
        return redirect(url_for('validations.index'))

    label = role.label
    log_action('role.delete', 'role', role_id, f'מחיקת תפקיד: {label}')
    db.session.delete(role)
    db.session.commit()
    flash(f'תפקיד "{label}" נמחק', 'success')
    return redirect(url_for('validations.index'))
