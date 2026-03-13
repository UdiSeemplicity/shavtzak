from datetime import date, datetime, timedelta, time
from app.extensions import db
from app.models.shift import Shift
from app.models.post import Post


def generate_week_shifts(week_start: date, post_id: int = None,
                         target_dates: list = None) -> int:
    """Generate shifts for a week based on each post's duration settings.

    For each active post, creates consecutive shifts of
    `post.shift_duration_hours` length, starting at `post.shift_start_time`,
    covering the full 24-hour cycle, for every day of the week.

    Skips shifts that already exist (same post, date, start_time).
    Skips past dates (before today).
    Also generates standby shifts for patrol posts.

    Args:
        week_start: The Sunday that starts the week.
        post_id: If set, only generate for this post.
        target_dates: If set, only generate for these dates.

    Returns the number of NEW shifts created.
    """
    today = date.today()
    week_end = week_start + timedelta(days=7)

    if post_id:
        posts = Post.query.filter_by(id=post_id, is_active=True).all()
    else:
        posts = Post.query.filter_by(is_active=True).all()
    count = 0

    # Collect post IDs that generate standby
    standby_source_ids = set()

    for post in posts:
        # Skip the standby target post — its shifts are auto-generated
        if 'כוננות' in post.name:
            continue

        if post.generates_standby:
            standby_source_ids.add(post.id)

        duration_hours = post.shift_duration_hours or 4
        cycle_start = post.shift_start_time or time(6, 0)
        shift_type = post.post_type  # 'guard' or 'patrol'

        for day_offset in range(7):
            shift_date = week_start + timedelta(days=day_offset)

            # Skip past dates
            if shift_date < today:
                continue

            # Skip dates not in target list
            if target_dates and shift_date not in target_dates:
                continue

            # Generate consecutive shifts to fill 24 hours
            current_start = datetime.combine(shift_date, cycle_start)
            cycle_end = current_start + timedelta(hours=24)

            while current_start < cycle_end:
                current_end = current_start + timedelta(hours=duration_hours)

                # Use shift_date (cycle base day) as the date, not current_start.date().
                # Military day runs 06:00→06:00, so post-midnight shifts (e.g., 02:00 Sun)
                # belong to the previous day's cycle (Saturday).
                # This ensures all shifts stay within date < week_end filters.

                # Skip if shift already exists (check by post + start_time,
                # ignore date to handle existing data from before this fix)
                existing = Shift.query.filter_by(
                    post_id=post.id,
                    start_time=current_start,
                ).first()

                if not existing:
                    shift = Shift(
                        post_id=post.id,
                        shift_type=shift_type,
                        start_time=current_start,
                        end_time=current_end,
                        date=shift_date,
                    )
                    db.session.add(shift)
                    count += 1

                current_start = current_end

    # Flush to get IDs for patrol shifts before creating standby
    db.session.flush()

    # Generate standby shifts for patrol posts that have generates_standby=True
    standby_count = _generate_standby_shifts(week_start, week_end,
                                             target_dates=target_dates,
                                             source_post_ids=standby_source_ids)

    db.session.commit()
    return count + standby_count


def _generate_standby_shifts(week_start: date, week_end: date,
                             target_dates: list = None,
                             source_post_ids: set = None) -> int:
    """Generate standby shifts for patrol posts that have generates_standby=True.

    For each qualifying patrol shift, creates a standby shift of the same
    duration starting when the patrol ends, on the כיתת כוננות post.
    Only creates if no standby already exists for that time slot.
    """
    if not source_post_ids:
        return 0

    # Find the standby post (כיתת כוננות)
    standby_post = Post.query.filter(
        Post.is_active == True,
        Post.name.contains('כוננות'),
    ).first()

    if not standby_post:
        return 0

    patrol_posts = Post.query.filter(
        Post.is_active == True,
        Post.id.in_(source_post_ids),
    ).all()
    count = 0

    # Include patrols from the day before the week — their standby may fall
    # on the first day of this week (e.g. Sat 22:00-06:00 → Sun 06:00-14:00).
    prev_day = week_start - timedelta(days=1)

    for post in patrol_posts:
        patrol_shifts = Shift.query.filter(
            Shift.post_id == post.id,
            Shift.date >= prev_day,
            Shift.date < week_end,
            Shift.shift_type == 'patrol',
        ).order_by(Shift.start_time).all()

        for patrol in patrol_shifts:
            # Standby starts when patrol ends, same duration
            duration = patrol.end_time - patrol.start_time
            standby_start = patrol.end_time
            standby_end = standby_start + duration

            # Skip if patrol date not in target dates
            if target_dates and patrol.date not in target_dates:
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
                date=standby_start.date(),  # Calendar date of the standby itself
                source_shift_id=patrol.id,
            )
            db.session.add(standby)
            count += 1

    return count
