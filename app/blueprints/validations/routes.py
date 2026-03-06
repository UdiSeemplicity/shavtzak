from flask import render_template
from flask_login import login_required
from app.blueprints.validations import validations_bp
from app.extensions import db
from app.models.soldier import Soldier, SoldierConstraint
from app.models.shift import Shift, ShiftTemplate
from app.models.assignment import ShiftAssignment
from app.models.post import (
    Post, PostRoleRequirement,
    ROLE_LABELS, REQUIREMENT_ROLE_LABELS, REQUIREMENT_ROLE_MAP, ROLE_POST_RESTRICTIONS,
)
from app.services.assignment_engine import (
    MINIMUM_REST_HOURS, HISTORY_WINDOW_DAYS,
    WEIGHT_TOTAL_SHIFTS, WEIGHT_TYPE_SHIFTS,
    WEIGHT_REST_PER_HOUR, WEIGHT_NEGATIVE_PREF,
    WEIGHT_POSITIVE_PREF, WEIGHT_POST_REPEAT,
    WEIGHT_POST_CONCENTRATION, TIEBREAKER_MAX,
)
from app.auth_utils import admin_required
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

    # ── Role mapping for display ──
    role_mapping_display = []
    for req_role, soldier_roles in REQUIREMENT_ROLE_MAP.items():
        role_mapping_display.append({
            'requirement': REQUIREMENT_ROLE_LABELS.get(req_role, req_role),
            'roles': ', '.join(ROLE_LABELS.get(r, r) for r in sorted(soldier_roles)),
        })

    post_restrictions_display = []
    for role, post_substr in ROLE_POST_RESTRICTIONS.items():
        post_restrictions_display.append({
            'role': ROLE_LABELS.get(role, role),
            'restriction': 'רק בעמדות {}'.format(post_substr),
        })

    # ── Scoring params ──
    scoring_params = [
        {'name': 'MINIMUM_REST_HOURS', 'value': MINIMUM_REST_HOURS, 'desc': 'שעות מנוחה מינימלית בין משמרות'},
        {'name': 'HISTORY_WINDOW_DAYS', 'value': HISTORY_WINDOW_DAYS, 'desc': 'ימים אחורה לחישוב עומס'},
        {'name': 'WEIGHT_TOTAL_SHIFTS', 'value': WEIGHT_TOTAL_SHIFTS, 'desc': 'עונש לכל משמרת בהיסטוריה'},
        {'name': 'WEIGHT_TYPE_SHIFTS', 'value': WEIGHT_TYPE_SHIFTS, 'desc': 'עונש לכל משמרת מאותו סוג (שמירה/סיור)'},
        {'name': 'WEIGHT_POST_REPEAT', 'value': WEIGHT_POST_REPEAT, 'desc': 'עונש לכל משמרת באותה עמדה (גיוון עמדות)'},
        {'name': 'WEIGHT_POST_CONCENTRATION', 'value': WEIGHT_POST_CONCENTRATION, 'desc': 'עונש ריכוז — אחוז גבוה באותה עמדה מעלה עונש בריבוע'},
        {'name': 'WEIGHT_REST_PER_HOUR', 'value': WEIGHT_REST_PER_HOUR, 'desc': 'בונוס לכל שעת מנוחה (מקסימום 48 שעות)'},
        {'name': 'TIEBREAKER_MAX', 'value': TIEBREAKER_MAX, 'desc': 'גורם אקראי למניעת שוויון'},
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
                           scoring_params=scoring_params,
                           force_status=force_status,
                           role_labels=ROLE_LABELS)
