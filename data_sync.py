"""Export local data to JSON / Import JSON into remote DB.

Usage:
    Export (local):   flask data-export
    Import (remote):  flask data-import
"""
import json
from datetime import datetime, date, time
from app import create_app
from app.extensions import db
from app.models import (
    Soldier, SoldierConstraint, SoldierHomeLeave, Post, PostRoleRequirement,
    Shift, ShiftTemplate, ShiftAssignment, WeekSnapshot
)


def dt(val):
    """Serialize datetime/date/time to ISO string."""
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, time):
        return val.isoformat()
    return str(val)


def register_commands(app):
    import click

    @app.cli.command('data-export')
    @click.option('--mahlaka-id', type=int, default=None, help='Export only this mahlaka (default: all)')
    def data_export(mahlaka_id):
        """Export all data to data_dump.json"""
        soldiers_q = Soldier.query
        posts_q = Post.query
        if mahlaka_id:
            soldiers_q = soldiers_q.filter_by(mahlaka_id=mahlaka_id)
            posts_q = posts_q.filter_by(mahlaka_id=mahlaka_id)

        soldiers = soldiers_q.all()
        soldier_ids = {s.id for s in soldiers}
        posts = posts_q.all()
        post_ids = {p.id for p in posts}

        data = {
            'soldiers': [{
                'id': s.id, 'first_name': s.first_name, 'last_name': s.last_name,
                'phone': s.phone, 'is_active': s.is_active, 'is_available': s.is_available,
                'is_at_home': s.is_at_home, 'role': s.role, 'notes': s.notes,
                'created_at': dt(s.created_at), 'updated_at': dt(s.updated_at),
                'mahlaka_id': s.mahlaka_id,
            } for s in soldiers],

            'soldier_constraints': [{
                'id': c.id, 'soldier_id': c.soldier_id, 'constraint_type': c.constraint_type,
                'start_time': dt(c.start_time), 'end_time': dt(c.end_time),
                'reason': c.reason, 'is_recurring': c.is_recurring,
                'day_of_week': c.day_of_week, 'created_at': dt(c.created_at),
            } for c in SoldierConstraint.query.all() if not mahlaka_id or c.soldier_id in soldier_ids],

            'soldier_home_leaves': [{
                'id': l.id, 'soldier_id': l.soldier_id,
                'start_time': dt(l.start_time), 'end_time': dt(l.end_time),
                'reason': l.reason, 'created_at': dt(l.created_at),
            } for l in SoldierHomeLeave.query.all() if not mahlaka_id or l.soldier_id in soldier_ids],

            'posts': [{
                'id': p.id, 'name': p.name, 'post_type': p.post_type,
                'description': p.description, 'soldiers_required': p.soldiers_required,
                'is_active': p.is_active, 'created_at': dt(p.created_at),
                'shift_duration_hours': p.shift_duration_hours,
                'shift_start_time': dt(p.shift_start_time),
                'mahlaka_id': p.mahlaka_id,
                'generates_standby': p.generates_standby,
                'excluded_roles': p.excluded_roles_json,
            } for p in posts],

            'post_role_requirements': [{
                'id': r.id, 'post_id': r.post_id, 'role': r.role, 'count': r.count,
            } for r in PostRoleRequirement.query.all() if not mahlaka_id or r.post_id in post_ids],

            'shift_templates': [{
                'id': t.id, 'post_id': t.post_id, 'day_of_week': t.day_of_week,
                'start_hour': dt(t.start_hour), 'end_hour': dt(t.end_hour),
                'shift_type': t.shift_type, 'is_active': t.is_active,
            } for t in ShiftTemplate.query.all() if not mahlaka_id or t.post_id in post_ids],

            'shifts': [{
                'id': s.id, 'post_id': s.post_id, 'shift_type': s.shift_type,
                'start_time': dt(s.start_time), 'end_time': dt(s.end_time),
                'date': dt(s.date), 'is_locked': s.is_locked, 'notes': s.notes,
                'created_at': dt(s.created_at), 'source_shift_id': s.source_shift_id,
            } for s in Shift.query.all() if not mahlaka_id or s.post_id in post_ids],

            'shift_assignments': [{
                'id': a.id, 'shift_id': a.shift_id, 'soldier_id': a.soldier_id,
                'assigned_by': a.assigned_by, 'assigned_at': dt(a.assigned_at),
                'status': a.status,
            } for a in ShiftAssignment.query.all() if not mahlaka_id or a.soldier_id in soldier_ids],
        }

        with open('data_dump.json', 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        for key, rows in data.items():
            click.echo(f"  {key}: {len(rows)} records")
        click.echo("Exported to data_dump.json")

    @app.cli.command('data-import')
    @click.option('--mahlaka-id', type=int, required=True, help='Mahlaka ID to import data into')
    def data_import(mahlaka_id):
        """Import data from data_dump.json"""
        with open('data_dump.json', 'r', encoding='utf-8') as f:
            data = json.load(f)

        def parse_dt(val):
            if val is None:
                return None
            return datetime.fromisoformat(val)

        def parse_date(val):
            if val is None:
                return None
            return date.fromisoformat(val)

        def parse_time(val):
            if val is None:
                return None
            return time.fromisoformat(val)

        # Clear existing data (disable FK checks for clean wipe)
        click.echo("Clearing existing data...")
        db.session.execute(db.text('SET session_replication_role = replica'))
        ShiftAssignment.query.delete()
        Shift.query.delete()
        ShiftTemplate.query.delete()
        PostRoleRequirement.query.delete()
        SoldierConstraint.query.delete()
        SoldierHomeLeave.query.delete()
        WeekSnapshot.query.delete()
        Soldier.query.delete()
        Post.query.delete()
        db.session.execute(db.text('SET session_replication_role = DEFAULT'))
        db.session.commit()

        # Import soldiers
        for row in data.get('soldiers', []):
            db.session.execute(db.text(
                "INSERT INTO soldiers (id, first_name, last_name, phone, is_active, is_available, is_at_home, role, notes, created_at, updated_at, mahlaka_id) "
                "VALUES (:id, :first_name, :last_name, :phone, :is_active, :is_available, :is_at_home, :role, :notes, :created_at, :updated_at, :mahlaka_id)"
            ), {**row, 'is_at_home': row.get('is_at_home', False),
                'created_at': parse_dt(row['created_at']), 'updated_at': parse_dt(row['updated_at']),
                'mahlaka_id': row.get('mahlaka_id', mahlaka_id)})
        click.echo(f"  soldiers: {len(data.get('soldiers', []))}")

        # Import posts
        for row in data.get('posts', []):
            db.session.execute(db.text(
                "INSERT INTO posts (id, name, post_type, description, soldiers_required, is_active, created_at, "
                "shift_duration_hours, shift_start_time, mahlaka_id, generates_standby, excluded_roles) "
                "VALUES (:id, :name, :post_type, :description, :soldiers_required, :is_active, :created_at, "
                ":shift_duration_hours, :shift_start_time, :mahlaka_id, :generates_standby, :excluded_roles)"
            ), {**row, 'created_at': parse_dt(row['created_at']),
                'shift_duration_hours': row.get('shift_duration_hours', 4),
                'shift_start_time': parse_time(row.get('shift_start_time', '06:00:00')),
                'mahlaka_id': row.get('mahlaka_id', mahlaka_id),
                'generates_standby': row.get('generates_standby', False),
                'excluded_roles': row.get('excluded_roles', '[]')})
        click.echo(f"  posts: {len(data.get('posts', []))}")

        # Import post_role_requirements
        for row in data.get('post_role_requirements', []):
            db.session.execute(db.text(
                "INSERT INTO post_role_requirements (id, post_id, role, count) "
                "VALUES (:id, :post_id, :role, :count)"
            ), row)
        click.echo(f"  post_role_requirements: {len(data.get('post_role_requirements', []))}")

        # Import soldier_constraints
        for row in data.get('soldier_constraints', []):
            db.session.execute(db.text(
                "INSERT INTO soldier_constraints (id, soldier_id, constraint_type, start_time, end_time, reason, is_recurring, day_of_week, created_at) "
                "VALUES (:id, :soldier_id, :constraint_type, :start_time, :end_time, :reason, :is_recurring, :day_of_week, :created_at)"
            ), {**row, 'start_time': parse_dt(row['start_time']), 'end_time': parse_dt(row['end_time']),
                'created_at': parse_dt(row['created_at'])})
        click.echo(f"  soldier_constraints: {len(data.get('soldier_constraints', []))}")

        # Import soldier_home_leaves
        for row in data.get('soldier_home_leaves', []):
            db.session.execute(db.text(
                "INSERT INTO soldier_home_leaves (id, soldier_id, start_time, end_time, reason, created_at) "
                "VALUES (:id, :soldier_id, :start_time, :end_time, :reason, :created_at)"
            ), {**row, 'start_time': parse_dt(row['start_time']), 'end_time': parse_dt(row['end_time']),
                'created_at': parse_dt(row['created_at'])})
        click.echo(f"  soldier_home_leaves: {len(data.get('soldier_home_leaves', []))}")

        # Import shift_templates
        for row in data.get('shift_templates', []):
            db.session.execute(db.text(
                "INSERT INTO shift_templates (id, post_id, day_of_week, start_hour, end_hour, shift_type, is_active) "
                "VALUES (:id, :post_id, :day_of_week, :start_hour, :end_hour, :shift_type, :is_active)"
            ), {**row, 'start_hour': parse_time(row['start_hour']), 'end_hour': parse_time(row['end_hour'])})
        click.echo(f"  shift_templates: {len(data.get('shift_templates', []))}")

        # Import shifts (source_shift_id=NULL first pass)
        for row in data.get('shifts', []):
            db.session.execute(db.text(
                "INSERT INTO shifts (id, post_id, shift_type, start_time, end_time, date, is_locked, notes, created_at, source_shift_id) "
                "VALUES (:id, :post_id, :shift_type, :start_time, :end_time, :date, :is_locked, :notes, :created_at, NULL)"
            ), {**row, 'start_time': parse_dt(row['start_time']), 'end_time': parse_dt(row['end_time']),
                'date': parse_date(row['date']), 'created_at': parse_dt(row['created_at'])})
        # Second pass: set source_shift_id
        for row in data.get('shifts', []):
            if row.get('source_shift_id'):
                db.session.execute(db.text(
                    "UPDATE shifts SET source_shift_id = :source_shift_id WHERE id = :id"
                ), {'id': row['id'], 'source_shift_id': row['source_shift_id']})
        click.echo(f"  shifts: {len(data.get('shifts', []))}")

        # Import shift_assignments
        for row in data.get('shift_assignments', []):
            db.session.execute(db.text(
                "INSERT INTO shift_assignments (id, shift_id, soldier_id, assigned_by, assigned_at, status) "
                "VALUES (:id, :shift_id, :soldier_id, :assigned_by, :assigned_at, :status)"
            ), {**row, 'assigned_at': parse_dt(row['assigned_at'])})
        click.echo(f"  shift_assignments: {len(data.get('shift_assignments', []))}")

        db.session.commit()
        click.echo("Import complete!")
