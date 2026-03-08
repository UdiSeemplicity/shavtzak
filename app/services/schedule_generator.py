from datetime import date, datetime, timedelta, time
from app.extensions import db
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment
from app.models.post import Post


def generate_week_shifts(week_start: date) -> int:
    """Generate shifts for a week based on each post's duration settings.

    For each active post, creates consecutive shifts of
    `post.shift_duration_hours` length, starting at `post.shift_start_time`,
    covering the full 24-hour cycle, for every day of the week.

    Skips shifts that already exist (same post, date, start_time).
    Also generates standby shifts for patrol posts.

    Returns the number of NEW shifts created.
    """
    week_end = week_start + timedelta(days=7)
    posts = Post.query.filter_by(is_active=True).all()
    count = 0

    for post in posts:
        # Skip the standby post — it's auto-generated from patrol shifts
        if 'כוננות' in post.name:
            continue

        duration_hours = post.shift_duration_hours or 4
        cycle_start = post.shift_start_time or time(6, 0)
        shift_type = post.post_type  # 'guard' or 'patrol'

        for day_offset in range(7):
            shift_date = week_start + timedelta(days=day_offset)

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

            # Check for ANY existing shift on the standby post at this time
            # (regardless of shift_type — old ones may have 'guard' from before)
            existing_shifts = Shift.query.filter_by(
                post_id=standby_post.id,
                start_time=standby_start,
            ).all()

            if existing_shifts:
                # Keep the first one, delete duplicates
                primary = existing_shifts[0]
                for dup in existing_shifts[1:]:
                    ShiftAssignment.query.filter_by(shift_id=dup.id).delete()
                    db.session.delete(dup)

                # Ensure correct type and link
                if primary.shift_type != 'standby':
                    primary.shift_type = 'standby'
                if primary.source_shift_id is None:
                    primary.source_shift_id = patrol.id
                    count += 1
                continue

            standby = Shift(
                post_id=standby_post.id,
                shift_type='standby',
                start_time=standby_start,
                end_time=standby_end,
                date=patrol.date,  # Same "military day" as the source patrol
                source_shift_id=patrol.id,
            )
            db.session.add(standby)
            count += 1

    return count
