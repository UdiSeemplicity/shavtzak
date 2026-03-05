from datetime import date, datetime, timedelta
from app.extensions import db
from app.models.shift import Shift, ShiftTemplate
from app.models.assignment import ShiftAssignment
from app.models.post import Post


def generate_week_shifts(week_start: date) -> int:
    """Generate Shift records for a week from active ShiftTemplates.

    Only adds missing shifts — existing shifts (and their assignments)
    are preserved. Also generates standby shifts for new patrol shifts.

    Returns the number of NEW shifts created.
    """
    week_end = week_start + timedelta(days=7)

    # Generate from active templates (skip if shift already exists)
    templates = ShiftTemplate.query.filter_by(is_active=True).all()
    count = 0

    for template in templates:
        # Find the date in this week matching the template's day_of_week
        offset = (template.day_of_week - week_start.weekday()) % 7
        shift_date = week_start + timedelta(days=offset)

        # Handle overnight shifts (end_hour < start_hour)
        start_dt = datetime.combine(shift_date, template.start_hour)
        if template.end_hour <= template.start_hour:
            end_dt = datetime.combine(shift_date + timedelta(days=1), template.end_hour)
        else:
            end_dt = datetime.combine(shift_date, template.end_hour)

        # Skip if a shift already exists for this slot (any state)
        existing = Shift.query.filter_by(
            post_id=template.post_id,
            date=shift_date,
            start_time=start_dt,
        ).first()

        if existing:
            continue

        shift = Shift(
            post_id=template.post_id,
            shift_type=template.shift_type,
            start_time=start_dt,
            end_time=end_dt,
            date=shift_date,
        )
        db.session.add(shift)
        count += 1

    # Flush to get IDs for patrol shifts before creating standby
    db.session.flush()

    # Generate standby shifts for patrol posts
    standby_count = _generate_standby_shifts(week_start, week_end)

    db.session.commit()
    return count + standby_count


def _generate_standby_shifts(week_start: date, week_end: date) -> int:
    """Generate standby shifts: after each patrol, same soldiers go on כיתת כוננות.

    For each patrol shift, creates a standby shift of the same duration
    starting when the patrol ends, on the כיתת כוננות post.
    Only creates if no standby already exists for that time slot.
    """
    # Find the standby post (כיתת כוננות)
    standby_post = Post.query.filter(
        Post.is_active == True,
        Post.name.contains('כוננות'),
    ).first()

    if not standby_post:
        return 0

    patrol_posts = Post.query.filter_by(is_active=True, post_type='patrol').all()
    count = 0

    for post in patrol_posts:
        patrol_shifts = Shift.query.filter(
            Shift.post_id == post.id,
            Shift.date >= week_start,
            Shift.date < week_end,
            Shift.shift_type == 'patrol',
        ).order_by(Shift.start_time).all()

        for patrol in patrol_shifts:
            # Standby starts when patrol ends, same duration
            duration = patrol.end_time - patrol.start_time
            standby_start = patrol.end_time
            standby_end = standby_start + duration

            # Skip if standby would go beyond the week
            if standby_start.date() >= week_end:
                continue

            # Skip if standby already exists for this slot
            existing = Shift.query.filter_by(
                post_id=standby_post.id,
                start_time=standby_start,
                shift_type='standby',
            ).first()
            if existing:
                continue

            standby = Shift(
                post_id=standby_post.id,
                shift_type='standby',
                start_time=standby_start,
                end_time=standby_end,
                date=standby_start.date(),
                source_shift_id=patrol.id,
            )
            db.session.add(standby)
            count += 1

    return count
