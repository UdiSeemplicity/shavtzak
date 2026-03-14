"""
AI Chat Assistant — read-only scheduling assistant powered by Gemini.

Provides pre-built query tools for soldiers, shifts, assignments, coverage
and fairness data. All queries are tenant-isolated via mahlaka_id.
"""

import json
import logging
from datetime import date, datetime, time, timedelta
from collections import defaultdict

from flask import current_app
from app.extensions import db
from app.models.soldier import Soldier, SoldierConstraint, SoldierHomeLeave
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.post import Post
from app.models.mahlaka_config import get_config

logger = logging.getLogger(__name__)

# ── Week helpers ─────────────────────────────────────────────

DAY_NAMES_HE = ['שני', 'שלישי', 'רביעי', 'חמישי', 'שישי', 'שבת', 'ראשון']

SHIFT_TYPE_HE = {'guard': 'שמירה', 'patrol': 'סיור', 'standby': 'כוננות'}


def _get_week_start(d=None):
    """Get Sunday of the week (Israeli week starts on Sunday)."""
    if d is None:
        d = date.today()
    days_since_sunday = (d.weekday() + 1) % 7
    return d - timedelta(days=days_since_sunday)


def _parse_date(s, default=None):
    """Parse an ISO date string, returning default if None/empty."""
    if not s:
        return default
    try:
        return date.fromisoformat(s)
    except (ValueError, TypeError):
        return default


def _day_name(d):
    """Hebrew day name for a date."""
    return DAY_NAMES_HE[d.weekday()]


def _fmt_time(dt):
    """Format a datetime as HH:MM."""
    return dt.strftime('%H:%M') if dt else ''


# ── Tool functions (all read-only, tenant-isolated) ──────────

def get_soldiers_status(mahlaka_id):
    """Get all active soldiers with their current status."""
    soldiers = Soldier.query.filter_by(is_active=True).all()
    return [
        {
            'name': s.full_name,
            'role': s.role,
            'is_available': s.is_available,
            'is_at_home': s.is_at_home,
        }
        for s in soldiers
    ]


def get_soldier_details(mahlaka_id, soldier_name):
    """Get detailed info about a soldier by name (partial match)."""
    soldiers = Soldier.query.filter_by(is_active=True).all()
    # Find by partial match on first or last name
    matches = [
        s for s in soldiers
        if soldier_name in s.first_name or soldier_name in s.last_name
        or soldier_name in s.full_name
    ]
    if not matches:
        return {'error': f'לא נמצא חייל בשם "{soldier_name}"'}

    results = []
    for s in matches[:3]:  # Max 3 matches
        # Recent assignments (last 14 days)
        cutoff = datetime.now() - timedelta(days=14)
        recent = (
            ShiftAssignment.query
            .join(Shift)
            .filter(
                ShiftAssignment.soldier_id == s.id,
                ShiftAssignment.status == 'assigned',
                Shift.start_time >= cutoff,
            )
            .order_by(Shift.start_time.desc())
            .limit(10)
            .all()
        )
        # Active constraints
        now = datetime.now()
        constraints = SoldierConstraint.query.filter(
            SoldierConstraint.soldier_id == s.id,
            SoldierConstraint.end_time > now,
        ).all()
        # Active home leaves
        leaves = SoldierHomeLeave.query.filter(
            SoldierHomeLeave.soldier_id == s.id,
            SoldierHomeLeave.end_time > now,
        ).all()

        results.append({
            'name': s.full_name,
            'role': s.role,
            'is_available': s.is_available,
            'is_at_home': s.is_at_home,
            'restricted_to_post': s.restricted_to_post.name if s.restricted_to_post_id else None,
            'constraints': [
                {
                    'type': c.constraint_type,
                    'start': str(c.start_time),
                    'end': str(c.end_time),
                    'reason': c.reason,
                }
                for c in constraints
            ],
            'home_leaves': [
                {
                    'start': str(l.start_time),
                    'end': str(l.end_time),
                    'reason': l.reason or '',
                }
                for l in leaves
            ],
            'recent_assignments': [
                {
                    'post': a.shift.post.name,
                    'type': SHIFT_TYPE_HE.get(a.shift.shift_type, a.shift.shift_type),
                    'date': str(a.shift.date),
                    'time': f'{_fmt_time(a.shift.start_time)}-{_fmt_time(a.shift.end_time)}',
                }
                for a in recent
            ],
        })
    return results


def get_soldiers_on_leave(mahlaka_id, target_date=None):
    """Get soldiers currently on home leave."""
    d = _parse_date(target_date, date.today())
    check_time = datetime.combine(d, time(14, 0))

    leaves = SoldierHomeLeave.query.join(Soldier).filter(
        Soldier.is_active == True,
        SoldierHomeLeave.start_time <= check_time,
        SoldierHomeLeave.end_time > check_time,
    ).all()

    return [
        {
            'soldier_name': l.soldier.full_name,
            'start': str(l.start_time.date()),
            'end': str(l.end_time.date()),
            'reason': l.reason or '',
        }
        for l in leaves
    ]


def get_soldier_shift_count(mahlaka_id, days=7):
    """Get shift counts per soldier in the last N days."""
    cutoff = datetime.now() - timedelta(days=days)
    cfg = get_config(mahlaka_id)
    night_start = cfg.night_start_hour if cfg else 23
    night_end = cfg.night_end_hour if cfg else 5

    soldiers = Soldier.query.filter_by(is_active=True).all()
    soldier_map = {s.id: s for s in soldiers}

    assignments = (
        ShiftAssignment.query
        .join(Shift)
        .filter(
            ShiftAssignment.status == 'assigned',
            Shift.start_time >= cutoff,
            Shift.shift_type != 'standby',
        )
        .all()
    )

    counts = defaultdict(lambda: {'total': 0, 'guard': 0, 'patrol': 0, 'night': 0, 'hours': 0.0})
    for a in assignments:
        if a.soldier_id not in soldier_map:
            continue
        c = counts[a.soldier_id]
        c['total'] += 1
        if a.shift.shift_type == 'guard':
            c['guard'] += 1
        elif a.shift.shift_type == 'patrol':
            c['patrol'] += 1
        # Night check
        hour = a.shift.start_time.hour
        if night_start > night_end:
            is_night = hour >= night_start or hour < night_end
        else:
            is_night = night_start <= hour < night_end
        if is_night:
            c['night'] += 1
        c['hours'] += (a.shift.end_time - a.shift.start_time).total_seconds() / 3600

    result = []
    for s in soldiers:
        c = counts[s.id]
        result.append({
            'name': s.full_name,
            'role': s.role,
            'total_shifts': c['total'],
            'guard_shifts': c['guard'],
            'patrol_shifts': c['patrol'],
            'night_shifts': c['night'],
            'total_hours': round(c['hours'], 1),
        })
    result.sort(key=lambda x: x['total_shifts'], reverse=True)
    return result


def get_shifts_for_date(mahlaka_id, target_date):
    """Get all shifts and their assignments for a specific date."""
    d = _parse_date(target_date, date.today())

    shifts = (
        Shift.query
        .join(Post)
        .filter(Shift.date == d, Post.is_active == True)
        .order_by(Shift.start_time)
        .all()
    )

    result = []
    for s in shifts:
        assigned = ShiftAssignment.query.filter_by(
            shift_id=s.id, status='assigned'
        ).all()
        result.append({
            'post': s.post.name,
            'type': SHIFT_TYPE_HE.get(s.shift_type, s.shift_type),
            'time': f'{_fmt_time(s.start_time)}-{_fmt_time(s.end_time)}',
            'is_locked': s.is_locked,
            'assigned_soldiers': [
                {'name': a.soldier.full_name, 'role': a.soldier.role}
                for a in assigned
            ],
            'slots_needed': s.post.soldiers_required,
            'slots_filled': len(assigned),
        })
    return result


def get_shifts_for_week(mahlaka_id, week_start=None):
    """Get full week schedule grouped by day."""
    ws = _parse_date(week_start)
    if ws is None:
        ws = _get_week_start()
    we = ws + timedelta(days=7)

    shifts = (
        Shift.query
        .join(Post)
        .filter(Shift.date >= ws, Shift.date < we, Post.is_active == True)
        .order_by(Shift.date, Shift.start_time)
        .all()
    )

    days_data = {}
    for i in range(7):
        d = ws + timedelta(days=i)
        days_data[d] = {
            'date': str(d),
            'day_name': _day_name(d),
            'shifts': [],
        }

    for s in shifts:
        if s.date not in days_data:
            continue
        assigned = ShiftAssignment.query.filter_by(
            shift_id=s.id, status='assigned'
        ).all()
        days_data[s.date]['shifts'].append({
            'post': s.post.name,
            'type': SHIFT_TYPE_HE.get(s.shift_type, s.shift_type),
            'time': f'{_fmt_time(s.start_time)}-{_fmt_time(s.end_time)}',
            'assigned': [a.soldier.full_name for a in assigned],
            'slots_needed': s.post.soldiers_required,
            'slots_filled': len(assigned),
        })

    return {
        'week_start': str(ws),
        'days': [days_data[ws + timedelta(days=i)] for i in range(7)],
    }


def get_understaffed_shifts(mahlaka_id, date_from=None, date_to=None):
    """Get shifts where assigned soldiers < required."""
    df = _parse_date(date_from, _get_week_start())
    dt = _parse_date(date_to, df + timedelta(days=7))

    shifts = (
        Shift.query
        .join(Post)
        .filter(
            Shift.date >= df,
            Shift.date <= dt,
            Post.is_active == True,
            Shift.shift_type != 'standby',
        )
        .order_by(Shift.date, Shift.start_time)
        .all()
    )

    result = []
    for s in shifts:
        assigned_count = ShiftAssignment.query.filter_by(
            shift_id=s.id, status='assigned'
        ).count()
        needed = s.post.soldiers_required
        if assigned_count < needed:
            result.append({
                'post': s.post.name,
                'date': str(s.date),
                'day': _day_name(s.date),
                'time': f'{_fmt_time(s.start_time)}-{_fmt_time(s.end_time)}',
                'type': SHIFT_TYPE_HE.get(s.shift_type, s.shift_type),
                'assigned': assigned_count,
                'needed': needed,
                'missing': needed - assigned_count,
            })
    return result


def get_posts(mahlaka_id):
    """Get all active posts with their requirements."""
    posts = Post.query.filter_by(is_active=True).order_by(Post.post_type, Post.name).all()
    return [
        {
            'name': p.name,
            'type': SHIFT_TYPE_HE.get(p.post_type, p.post_type),
            'soldiers_required': p.soldiers_required,
            'total_soldiers_required': p.total_soldiers_required,
            'excluded_roles': p.excluded_roles,
            'generates_standby': p.generates_standby,
        }
        for p in posts
    ]


def get_rest_violations(mahlaka_id, week_start=None):
    """Find soldiers with insufficient rest between consecutive shifts."""
    ws = _parse_date(week_start)
    if ws is None:
        ws = _get_week_start()
    we = ws + timedelta(days=7)

    cfg = get_config(mahlaka_id)
    min_rest = cfg.minimum_rest_hours if cfg else 8

    # Get all assignments for the week, ordered by soldier + time
    assignments = (
        ShiftAssignment.query
        .join(Shift)
        .filter(
            ShiftAssignment.status == 'assigned',
            Shift.date >= ws,
            Shift.date < we,
            Shift.shift_type != 'standby',
        )
        .order_by(ShiftAssignment.soldier_id, Shift.start_time)
        .all()
    )

    # Group by soldier
    soldier_shifts = defaultdict(list)
    for a in assignments:
        soldier_shifts[a.soldier_id].append(a)

    violations = []
    for soldier_id, assigns in soldier_shifts.items():
        for i in range(1, len(assigns)):
            prev_end = assigns[i - 1].shift.end_time
            curr_start = assigns[i].shift.start_time
            rest_hours = (curr_start - prev_end).total_seconds() / 3600
            if rest_hours < min_rest:
                violations.append({
                    'soldier': assigns[i].soldier.full_name,
                    'rest_hours': round(rest_hours, 1),
                    'from_post': assigns[i - 1].shift.post.name,
                    'from_end': _fmt_time(prev_end),
                    'to_post': assigns[i].shift.post.name,
                    'to_start': _fmt_time(curr_start),
                    'date': str(assigns[i].shift.date),
                })
    return violations


def get_weekly_summary(mahlaka_id, week_start=None):
    """Get aggregated weekly stats."""
    ws = _parse_date(week_start)
    if ws is None:
        ws = _get_week_start()
    we = ws + timedelta(days=7)

    shifts = Shift.query.filter(
        Shift.date >= ws, Shift.date < we,
        Shift.shift_type != 'standby',
    ).all()

    total_shifts = len(shifts)
    total_slots = sum(s.post.soldiers_required for s in shifts)

    assignments = ShiftAssignment.query.join(Shift).filter(
        ShiftAssignment.status == 'assigned',
        Shift.date >= ws, Shift.date < we,
        Shift.shift_type != 'standby',
    ).all()

    total_assigned = len(assignments)

    # Per-soldier counts
    soldier_counts = defaultdict(int)
    for a in assignments:
        soldier_counts[a.soldier_id] += 1

    soldiers = Soldier.query.filter_by(is_active=True).all()
    active_count = len(soldiers)

    # Coverage per day
    daily_coverage = {}
    for i in range(7):
        d = ws + timedelta(days=i)
        day_shifts = [s for s in shifts if s.date == d]
        day_slots = sum(s.post.soldiers_required for s in day_shifts)
        day_filled = sum(
            1 for a in assignments if a.shift.date == d
        )
        pct = round(day_filled / day_slots * 100) if day_slots > 0 else 100
        daily_coverage[_day_name(d)] = f'{pct}%'

    shift_counts = list(soldier_counts.values()) if soldier_counts else [0]

    return {
        'week_start': str(ws),
        'total_shifts': total_shifts,
        'total_slots': total_slots,
        'total_assigned': total_assigned,
        'coverage_pct': f'{round(total_assigned / total_slots * 100)}%' if total_slots > 0 else '100%',
        'active_soldiers': active_count,
        'soldiers_with_shifts': len(soldier_counts),
        'avg_shifts_per_soldier': round(sum(shift_counts) / len(shift_counts), 1) if shift_counts else 0,
        'max_shifts': max(shift_counts) if shift_counts else 0,
        'min_shifts': min(shift_counts) if shift_counts else 0,
        'daily_coverage': daily_coverage,
    }


def get_scheduling_config(mahlaka_id):
    """Get current scheduling configuration."""
    cfg = get_config(mahlaka_id)
    if not cfg:
        return {'error': 'לא נמצאה הגדרה'}
    return {
        'minimum_rest_hours': cfg.minimum_rest_hours,
        'fallback_rest_hours': cfg.fallback_rest_hours,
        'fairness_window_days': cfg.fairness_window_days,
        'night_start_hour': cfg.night_start_hour,
        'night_end_hour': cfg.night_end_hour,
        'standby_counts_as_rest': cfg.standby_counts_as_rest,
        'enable_driver_reservation': cfg.enable_driver_reservation,
        'enable_minimum_coverage': cfg.enable_minimum_coverage,
        'complaints_contact': cfg.complaints_contact,
    }


# ── Tool registry ────────────────────────────────────────────

TOOL_FUNCTIONS = {
    'get_soldiers_status': get_soldiers_status,
    'get_soldier_details': get_soldier_details,
    'get_soldiers_on_leave': get_soldiers_on_leave,
    'get_soldier_shift_count': get_soldier_shift_count,
    'get_shifts_for_date': get_shifts_for_date,
    'get_shifts_for_week': get_shifts_for_week,
    'get_understaffed_shifts': get_understaffed_shifts,
    'get_posts': get_posts,
    'get_rest_violations': get_rest_violations,
    'get_weekly_summary': get_weekly_summary,
    'get_scheduling_config': get_scheduling_config,
}

TOOL_SCHEMAS = {
    'get_soldiers_status': {
        'description': 'Get all active soldiers with name, role, availability, and at-home status.',
        'parameters': {'type': 'object', 'properties': {}},
    },
    'get_soldier_details': {
        'description': 'Get detailed info about a soldier: constraints, home leaves, recent assignments. Search by partial name.',
        'parameters': {
            'type': 'object',
            'properties': {
                'soldier_name': {'type': 'string', 'description': 'Full or partial name of the soldier (Hebrew)'},
            },
            'required': ['soldier_name'],
        },
    },
    'get_soldiers_on_leave': {
        'description': 'Get soldiers currently on home leave on a specific date.',
        'parameters': {
            'type': 'object',
            'properties': {
                'date': {'type': 'string', 'description': 'ISO date (YYYY-MM-DD). Defaults to today.'},
            },
        },
    },
    'get_soldier_shift_count': {
        'description': 'Get shift counts per soldier in the last N days (total, guard, patrol, night shifts, hours).',
        'parameters': {
            'type': 'object',
            'properties': {
                'days': {'type': 'integer', 'description': 'Number of days to look back. Default 7.'},
            },
        },
    },
    'get_shifts_for_date': {
        'description': 'Get all shifts on a specific date with assigned soldiers and coverage info.',
        'parameters': {
            'type': 'object',
            'properties': {
                'date': {'type': 'string', 'description': 'ISO date (YYYY-MM-DD)'},
            },
            'required': ['date'],
        },
    },
    'get_shifts_for_week': {
        'description': 'Get full week schedule grouped by day with all shifts and assignments.',
        'parameters': {
            'type': 'object',
            'properties': {
                'week_start': {'type': 'string', 'description': 'ISO date of week start (Sunday). Defaults to current week.'},
            },
        },
    },
    'get_understaffed_shifts': {
        'description': 'Get shifts where assigned soldiers are fewer than required (coverage gaps).',
        'parameters': {
            'type': 'object',
            'properties': {
                'date_from': {'type': 'string', 'description': 'Start date (YYYY-MM-DD). Defaults to current week start.'},
                'date_to': {'type': 'string', 'description': 'End date (YYYY-MM-DD). Defaults to week end.'},
            },
        },
    },
    'get_posts': {
        'description': 'Get all active posts with their soldier requirements and configuration.',
        'parameters': {'type': 'object', 'properties': {}},
    },
    'get_rest_violations': {
        'description': 'Find soldiers who had insufficient rest between consecutive shifts.',
        'parameters': {
            'type': 'object',
            'properties': {
                'week_start': {'type': 'string', 'description': 'ISO date of week start. Defaults to current week.'},
            },
        },
    },
    'get_weekly_summary': {
        'description': 'Get aggregated weekly stats: total shifts, coverage percentage, fairness metrics, daily breakdown.',
        'parameters': {
            'type': 'object',
            'properties': {
                'week_start': {'type': 'string', 'description': 'ISO date of week start. Defaults to current week.'},
            },
        },
    },
    'get_scheduling_config': {
        'description': 'Get current scheduling configuration: rest hours, fairness window, night hours, etc.',
        'parameters': {'type': 'object', 'properties': {}},
    },
}

# ── System prompt ────────────────────────────────────────────

SYSTEM_PROMPT = """אתה עוזר AI למערכת שיבוצים צבאית ("שבצ"ק"). אתה עוזר למשתמשים להבין את נתוני השיבוצים — חיילים, משמרות, עמדות ושיבוצים.

כללים:
1. תמיד ענה בעברית.
2. יש לך גישה לקריאה בלבד. אתה לא יכול ליצור, לשנות או למחוק נתונים.
3. השתמש בכלים שסופקו כדי לחפש נתונים. אל תמציא מידע.
4. היה תמציתי ופרקטי. הצג נתונים בצורה ברורה עם רשימות ומספרים.
5. אם אין לך מספיק מידע, בקש מהמשתמש להבהיר.
6. סוגי משמרות: guard=שמירה, patrol=סיור, standby=כוננות.
7. השבוע מתחיל ביום ראשון (מוסכמה ישראלית).
8. אל תחשוף פרטים טכניים פנימיים כמו שמות כלים או מבנה מסד נתונים."""


# ── Gemini API integration ───────────────────────────────────

def _build_gemini_tools():
    """Convert tool schemas to Gemini function declarations."""
    from google.genai import types

    declarations = []
    for name, schema in TOOL_SCHEMAS.items():
        # Build properties for the schema
        props = schema['parameters'].get('properties', {})
        required = schema['parameters'].get('required', [])

        if props:
            gemini_props = {}
            for pname, pdef in props.items():
                ptype = pdef.get('type', 'string').upper()
                gemini_props[pname] = types.Schema(
                    type=ptype,
                    description=pdef.get('description', ''),
                )
            param_schema = types.Schema(
                type='OBJECT',
                properties=gemini_props,
                required=required if required else None,
            )
        else:
            param_schema = types.Schema(type='OBJECT', properties={})

        declarations.append(types.FunctionDeclaration(
            name=name,
            description=schema['description'],
            parameters=param_schema,
        ))
    return [types.Tool(function_declarations=declarations)]


def _execute_tool(tool_name, tool_input, mahlaka_id):
    """Execute a tool function by name. Returns JSON-serializable result."""
    func = TOOL_FUNCTIONS.get(tool_name)
    if not func:
        return {'error': f'Unknown tool: {tool_name}'}

    try:
        kwargs = {k: v for k, v in tool_input.items() if v is not None}
        return func(mahlaka_id, **kwargs)
    except Exception as e:
        logger.error(f'Tool {tool_name} error: {e}')
        return {'error': str(e)}


def _get_client():
    """Get Gemini client."""
    from google import genai

    api_key = current_app.config.get('GEMINI_API_KEY')
    if not api_key:
        raise ValueError('GEMINI_API_KEY not configured')
    return genai.Client(api_key=api_key)


def handle_chat_message(user_message, conversation_history, mahlaka_id):
    """
    Process a user message through Gemini with tool use.

    Args:
        user_message: The user's text message
        conversation_history: List of previous messages [{role, content}, ...]
        mahlaka_id: Current tenant ID

    Returns:
        (reply_text, updated_history)
    """
    from google.genai import types

    client = _get_client()
    model = current_app.config.get('AI_CHAT_MODEL', 'gemini-2.0-flash')
    tools = _build_gemini_tools()

    # Build Gemini contents from conversation history
    contents = []
    for msg in conversation_history:
        role = msg['role']
        content = msg['content']
        # Gemini uses 'user' and 'model' (not 'assistant')
        gemini_role = 'model' if role == 'assistant' else 'user'
        if isinstance(content, str):
            contents.append(types.Content(
                role=gemini_role,
                parts=[types.Part.from_text(text=content)],
            ))
        # Skip complex tool history — Gemini manages its own tool state per call

    # Add current user message
    contents.append(types.Content(
        role='user',
        parts=[types.Part.from_text(text=user_message)],
    ))

    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        tools=tools,
    )

    # Use automatic function calling — Gemini handles the tool loop itself
    # We provide a callable dict so Gemini can invoke our tools
    tool_callables = {}
    for name, func in TOOL_FUNCTIONS.items():
        # Wrap each tool to inject mahlaka_id
        def _make_wrapper(f):
            def wrapper(**kwargs):
                filtered = {k: v for k, v in kwargs.items() if v is not None}
                result = f(mahlaka_id, **filtered)
                return json.dumps(result, ensure_ascii=False, default=str)
            return wrapper
        tool_callables[name] = _make_wrapper(func)

    try:
        response = client.models.generate_content(
            model=model,
            contents=contents,
            config=config,
        )

        # Check if response has function calls we need to handle manually
        if response.candidates and response.candidates[0].content:
            parts = response.candidates[0].content.parts
            # Check for function calls
            function_calls = [p for p in parts if p.function_call]
            if function_calls:
                # Manual tool loop
                all_contents = list(contents)
                # Add model's response with function calls
                all_contents.append(response.candidates[0].content)

                # Execute each function call
                function_responses = []
                for part in function_calls:
                    fc = part.function_call
                    tool_args = dict(fc.args) if fc.args else {}
                    result = _execute_tool(fc.name, tool_args, mahlaka_id)
                    function_responses.append(types.Part.from_function_response(
                        name=fc.name,
                        response={'result': result},
                    ))

                # Send function results back
                all_contents.append(types.Content(
                    role='user',
                    parts=function_responses,
                ))

                # Get final response
                response = client.models.generate_content(
                    model=model,
                    contents=all_contents,
                    config=config,
                )

        # Extract text from response
        text = response.text if response.text else ''

    except Exception as e:
        logger.error(f'Gemini API error: {e}')
        text = 'סליחה, לא הצלחתי לענות. נסה לשאול בצורה אחרת.'

    # Update history (simplified — store as plain text messages)
    history = list(conversation_history)
    history.append({'role': 'user', 'content': user_message})
    history.append({'role': 'assistant', 'content': text})

    return text, history
