"""Quick script to show local DB state."""
from app import create_app
from app.extensions import db
from app.models.soldier import Soldier, SoldierConstraint
from app.models.post import Post, PostRoleRequirement
from app.models.shift import Shift, ShiftTemplate
from app.models.assignment import ShiftAssignment
from app.models.snapshot import WeekSnapshot, DbSnapshot
from app.models.user import User
from datetime import datetime
from collections import Counter

app = create_app()
with app.app_context():
    soldiers = Soldier.query.all()
    active = [s for s in soldiers if s.is_active]
    inactive = [s for s in soldiers if not s.is_active]
    constraints = SoldierConstraint.query.all()
    posts = Post.query.all()
    role_reqs = PostRoleRequirement.query.all()
    shifts = Shift.query.all()
    templates = ShiftTemplate.query.all()
    assignments = ShiftAssignment.query.all()
    week_snaps = WeekSnapshot.query.all()
    db_snaps = DbSnapshot.query.all()
    users = User.query.all()

    print("=== LOCAL DB STATE ===")
    print()
    print("Soldiers: {} (active: {}, inactive: {})".format(len(soldiers), len(active), len(inactive)))
    print("Constraints: {}".format(len(constraints)))
    print("Posts: {}".format(len(posts)))
    print("Role Requirements: {}".format(len(role_reqs)))
    print("Shift Templates: {}".format(len(templates)))
    print("Shifts: {}".format(len(shifts)))
    print("Assignments: {}".format(len(assignments)))
    print("Week Snapshots: {}".format(len(week_snaps)))
    print("DB Snapshots: {}".format(len(db_snaps)))
    print("Users: {}".format(len(users)))
    print()

    print("--- SOLDIERS (active) ---")
    for s in sorted(active, key=lambda x: x.last_name):
        roles = s.role if s.role else "-"
        home = " [HOME]" if s.is_at_home else ""
        print("  {} | roles: {}{}".format(s.full_name, roles, home))

    if inactive:
        print()
        print("--- SOLDIERS (inactive) ---")
        for s in sorted(inactive, key=lambda x: x.last_name):
            print("  {}".format(s.full_name))

    if constraints:
        print()
        print("--- CONSTRAINTS ---")
        now = datetime.now()
        active_c = [c for c in constraints if c.end_time > now or c.is_recurring]
        past_c = [c for c in constraints if c.end_time <= now and not c.is_recurring]
        print("  Active/Future: {}, Past: {}".format(len(active_c), len(past_c)))
        for c in sorted(active_c, key=lambda x: x.start_time):
            soldier = Soldier.query.get(c.soldier_id)
            name = soldier.full_name if soldier else "ID={}".format(c.soldier_id)
            fmt = "%d/%m/%Y %H:%M"
            print("  {}: {} | {} - {} | {}".format(
                name, c.constraint_type,
                c.start_time.strftime(fmt), c.end_time.strftime(fmt),
                c.reason or ""))

    print()
    print("--- POSTS ---")
    for p in posts:
        dur = "{}h".format(p.shift_duration_hours) if p.shift_duration_hours else "-"
        start = p.shift_start_time.strftime("%H:%M") if p.shift_start_time else "-"
        print("  {} | soldiers: {} | duration: {} | start: {}".format(
            p.name, p.soldiers_required, dur, start))
        reqs = PostRoleRequirement.query.filter_by(post_id=p.id).all()
        for r in reqs:
            print("    role: {} x{}".format(r.role, r.count))

    if shifts:
        print()
        print("--- SHIFTS (summary by date) ---")
        dates = [s.date.strftime("%d/%m/%Y") if s.date else "N/A" for s in shifts]
        date_counts = Counter(dates)
        for d, cnt in sorted(date_counts.items()):
            print("  {}: {} shifts".format(d, cnt))
        assigned = sum(1 for a in assignments if a.soldier_id is not None)
        print("  Total assignments: {} (with soldier: {})".format(len(assignments), assigned))

    if db_snaps:
        print()
        print("--- DB SNAPSHOTS ---")
        for snap in db_snaps:
            counts = snap.get_counts()
            print("  {} ({}) - {} records".format(
                snap.name, snap.created_at.strftime("%d/%m/%Y %H:%M"),
                sum(counts.values())))

    print()
    print("--- USERS ---")
    for u in users:
        print("  {} | {} | {}".format(u.username, u.role, u.display_name))
