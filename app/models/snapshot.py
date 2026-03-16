import json
from datetime import date, datetime, time, timedelta, timezone
from app.extensions import db
from app.models.shift import Shift, ShiftTemplate
from app.models.assignment import ShiftAssignment
from app.models.soldier import Soldier, SoldierConstraint, SoldierHomeLeave
from app.models.post import Post, PostRoleRequirement


class WeekSnapshot(db.Model):
    __tablename__ = 'week_snapshots'

    id = db.Column(db.Integer, primary_key=True)
    week_start = db.Column(db.Date, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    trigger = db.Column(db.String(50), nullable=False)  # 'generate', 'auto_assign', 'clear'
    data = db.Column(db.Text, nullable=False)  # JSON
    pending_approval = db.Column(db.Boolean, nullable=False, default=False)
    generated_by_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    mahlaka_id = db.Column(db.Integer, db.ForeignKey('mahlakas.id'), nullable=False, index=True)

    generated_by = db.relationship('User', foreign_keys=[generated_by_id])

    @staticmethod
    def save_snapshot(week_start: date, trigger: str):
        """Save current week state as a snapshot."""
        week_end = week_start + timedelta(days=7)

        shifts = Shift.query.filter(
            Shift.date >= week_start,
            Shift.date < week_end,
        ).all()

        snapshot_data = []
        for shift in shifts:
            assignments = ShiftAssignment.query.filter_by(shift_id=shift.id).all()
            snapshot_data.append({
                'post_id': shift.post_id,
                'shift_type': shift.shift_type,
                'start_time': shift.start_time.isoformat(),
                'end_time': shift.end_time.isoformat(),
                'date': shift.date.isoformat(),
                'is_locked': shift.is_locked,
                'source_shift_id': shift.source_shift_id,
                'assignments': [{
                    'soldier_id': a.soldier_id,
                    'assigned_by': a.assigned_by,
                    'status': a.status,
                    'is_draft': a.is_draft,
                } for a in assignments],
            })

        snapshot = WeekSnapshot(
            week_start=week_start,
            trigger=trigger,
            data=json.dumps(snapshot_data, ensure_ascii=False),
        )
        db.session.add(snapshot)
        db.session.commit()
        return snapshot

    @staticmethod
    def restore_snapshot(snapshot_id: int):
        """Restore a week from a snapshot. Returns number of shifts restored."""
        snapshot = WeekSnapshot.query.get(snapshot_id)
        if not snapshot:
            return 0

        week_start = snapshot.week_start
        week_end = week_start + timedelta(days=7)
        data = json.loads(snapshot.data)

        # Clear current week (standby first for FK safety)
        standby_shifts = Shift.query.filter(
            Shift.date >= week_start,
            Shift.date < week_end,
            Shift.shift_type == 'standby',
        ).all()
        for s in standby_shifts:
            ShiftAssignment.query.filter_by(shift_id=s.id).delete()
            db.session.delete(s)

        remaining = Shift.query.filter(
            Shift.date >= week_start,
            Shift.date < week_end,
        ).all()
        for s in remaining:
            ShiftAssignment.query.filter_by(shift_id=s.id).delete()
            db.session.delete(s)

        db.session.flush()

        # Restore shifts (non-standby first, then standby to resolve source_shift_id)
        non_standby = [d for d in data if d['shift_type'] != 'standby']
        standby_items = [d for d in data if d['shift_type'] == 'standby']

        # Map old shift IDs to new IDs, and end_time to new shift ID for standby linking
        old_id_to_new = {}  # old shift id -> new shift id
        end_time_to_new = {}  # (post_id, end_time_iso) -> new shift id (for patrol linking)

        for item in non_standby:
            shift = Shift(
                post_id=item['post_id'],
                shift_type=item['shift_type'],
                start_time=datetime.fromisoformat(item['start_time']),
                end_time=datetime.fromisoformat(item['end_time']),
                date=date.fromisoformat(item['date']),
                is_locked=item['is_locked'],
            )
            db.session.add(shift)
            db.session.flush()

            if item.get('_old_id'):
                old_id_to_new[item['_old_id']] = shift.id
            # Track patrol end times for standby linking
            if item['shift_type'] == 'patrol':
                end_time_to_new[item['end_time']] = shift.id

            for a_data in item['assignments']:
                assignment = ShiftAssignment(
                    shift_id=shift.id,
                    soldier_id=a_data['soldier_id'],
                    assigned_by=a_data['assigned_by'],
                    status=a_data['status'],
                    is_draft=a_data.get('is_draft', False),
                )
                db.session.add(assignment)

        # Now restore standby shifts, re-linking source_shift_id
        for item in standby_items:
            standby_start = datetime.fromisoformat(item['start_time'])
            # Find the patrol that ends when this standby starts
            source_id = end_time_to_new.get(item['start_time'])

            shift = Shift(
                post_id=item['post_id'],
                shift_type='standby',
                start_time=standby_start,
                end_time=datetime.fromisoformat(item['end_time']),
                date=standby_start.date(),
                is_locked=item['is_locked'],
                source_shift_id=source_id,
            )
            db.session.add(shift)
            db.session.flush()

            for a_data in item['assignments']:
                assignment = ShiftAssignment(
                    shift_id=shift.id,
                    soldier_id=a_data['soldier_id'],
                    assigned_by=a_data['assigned_by'],
                    status=a_data['status'],
                    is_draft=a_data.get('is_draft', False),
                )
                db.session.add(assignment)

        db.session.commit()
        return len(data)


def _dt(val):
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


class DbSnapshot(db.Model):
    __tablename__ = 'db_snapshots'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.String(200), default='')
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    data = db.Column(db.Text, nullable=False)  # Full JSON of all tables
    record_counts = db.Column(db.Text, nullable=False)  # Summary JSON
    mahlaka_id = db.Column(db.Integer, db.ForeignKey('mahlakas.id'), nullable=False, index=True)

    @staticmethod
    def create_snapshot(name: str, description: str = '') -> 'DbSnapshot':
        """Serialize all tables (except users) to JSON and save."""
        data = {
            'soldiers': [{
                'id': s.id, 'first_name': s.first_name, 'last_name': s.last_name,
                'phone': s.phone, 'is_active': s.is_active, 'is_available': s.is_available,
                'is_at_home': s.is_at_home, 'role': s.role, 'notes': s.notes,
                'created_at': _dt(s.created_at), 'updated_at': _dt(s.updated_at),
                'mahlaka_id': s.mahlaka_id,
                'restricted_to_post_id': s.restricted_to_post_id,
                'onboarding_until': _dt(s.onboarding_until),
            } for s in Soldier.query.all()],

            'soldier_constraints': [{
                'id': c.id, 'soldier_id': c.soldier_id, 'constraint_type': c.constraint_type,
                'start_time': _dt(c.start_time), 'end_time': _dt(c.end_time),
                'reason': c.reason, 'is_recurring': c.is_recurring,
                'day_of_week': c.day_of_week, 'created_at': _dt(c.created_at),
            } for c in SoldierConstraint.query.all()],

            'soldier_home_leaves': [{
                'id': l.id, 'soldier_id': l.soldier_id,
                'start_time': _dt(l.start_time), 'end_time': _dt(l.end_time),
                'reason': l.reason, 'created_at': _dt(l.created_at),
            } for l in SoldierHomeLeave.query.all()],

            'posts': [{
                'id': p.id, 'name': p.name, 'post_type': p.post_type,
                'description': p.description, 'soldiers_required': p.soldiers_required,
                'is_active': p.is_active, 'created_at': _dt(p.created_at),
                'shift_duration_hours': p.shift_duration_hours,
                'shift_start_time': _dt(p.shift_start_time),
                'mahlaka_id': p.mahlaka_id,
                'generates_standby': p.generates_standby,
                'excluded_roles': p.excluded_roles_json,
            } for p in Post.query.all()],

            'post_role_requirements': [{
                'id': r.id, 'post_id': r.post_id, 'role': r.role, 'count': r.count,
            } for r in PostRoleRequirement.query.all()],

            'shift_templates': [{
                'id': t.id, 'post_id': t.post_id, 'day_of_week': t.day_of_week,
                'start_hour': _dt(t.start_hour), 'end_hour': _dt(t.end_hour),
                'shift_type': t.shift_type, 'is_active': t.is_active,
            } for t in ShiftTemplate.query.all()],

            'shifts': [{
                'id': s.id, 'post_id': s.post_id, 'shift_type': s.shift_type,
                'start_time': _dt(s.start_time), 'end_time': _dt(s.end_time),
                'date': _dt(s.date), 'is_locked': s.is_locked, 'notes': s.notes,
                'created_at': _dt(s.created_at), 'source_shift_id': s.source_shift_id,
            } for s in Shift.query.all()],

            'shift_assignments': [{
                'id': a.id, 'shift_id': a.shift_id, 'soldier_id': a.soldier_id,
                'assigned_by': a.assigned_by, 'assigned_at': _dt(a.assigned_at),
                'status': a.status, 'is_draft': a.is_draft,
            } for a in ShiftAssignment.query.all()],
        }

        counts = {k: len(v) for k, v in data.items()}

        snapshot = DbSnapshot(
            name=name,
            description=description,
            data=json.dumps(data, ensure_ascii=False),
            record_counts=json.dumps(counts, ensure_ascii=False),
        )
        db.session.add(snapshot)
        db.session.commit()
        return snapshot

    @staticmethod
    def restore_snapshot(snapshot_id: int) -> dict:
        """Restore full DB from a snapshot. Returns record counts."""
        snapshot = DbSnapshot.query.get(snapshot_id)
        if not snapshot:
            return {}

        data = json.loads(snapshot.data)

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

        # Clear existing data in FK-safe order
        ShiftAssignment.query.delete()
        Shift.query.delete()
        ShiftTemplate.query.delete()
        PostRoleRequirement.query.delete()
        SoldierConstraint.query.delete()
        SoldierHomeLeave.query.delete()
        # Clear soldier FK to posts before deleting either table
        db.session.execute(db.text("UPDATE soldiers SET restricted_to_post_id = NULL"))
        Soldier.query.delete()
        Post.query.delete()
        db.session.flush()

        # Restore posts FIRST (soldiers may reference them via restricted_to_post_id)
        for row in data.get('posts', []):
            db.session.execute(db.text(
                "INSERT INTO posts (id, name, post_type, description, soldiers_required, "
                "is_active, created_at, shift_duration_hours, shift_start_time, mahlaka_id, "
                "generates_standby, excluded_roles) "
                "VALUES (:id, :name, :post_type, :description, :soldiers_required, "
                ":is_active, :created_at, :shift_duration_hours, :shift_start_time, :mahlaka_id, "
                ":generates_standby, :excluded_roles)"
            ), {**row,
                'created_at': parse_dt(row['created_at']),
                'shift_duration_hours': row.get('shift_duration_hours', 4),
                'shift_start_time': parse_time(row.get('shift_start_time', '06:00:00')),
                'mahlaka_id': row.get('mahlaka_id', snapshot.mahlaka_id),
                'generates_standby': row.get('generates_standby', False),
                'excluded_roles': row.get('excluded_roles', '[]')})

        # Restore soldiers (after posts exist for FK)
        for row in data.get('soldiers', []):
            db.session.execute(db.text(
                "INSERT INTO soldiers (id, first_name, last_name, phone, is_active, is_available, "
                "is_at_home, role, notes, created_at, updated_at, mahlaka_id, "
                "restricted_to_post_id, onboarding_until) "
                "VALUES (:id, :first_name, :last_name, :phone, :is_active, :is_available, "
                ":is_at_home, :role, :notes, :created_at, :updated_at, :mahlaka_id, "
                ":restricted_to_post_id, :onboarding_until)"
            ), {**row, 'is_at_home': row.get('is_at_home', False),
                'created_at': parse_dt(row['created_at']),
                'updated_at': parse_dt(row.get('updated_at')),
                'mahlaka_id': row.get('mahlaka_id', snapshot.mahlaka_id),
                'restricted_to_post_id': row.get('restricted_to_post_id'),
                'onboarding_until': parse_dt(row.get('onboarding_until'))})

        # Restore post_role_requirements
        for row in data.get('post_role_requirements', []):
            db.session.execute(db.text(
                "INSERT INTO post_role_requirements (id, post_id, role, count) "
                "VALUES (:id, :post_id, :role, :count)"
            ), row)

        # Restore soldier_constraints
        for row in data.get('soldier_constraints', []):
            db.session.execute(db.text(
                "INSERT INTO soldier_constraints (id, soldier_id, constraint_type, start_time, "
                "end_time, reason, is_recurring, day_of_week, created_at) "
                "VALUES (:id, :soldier_id, :constraint_type, :start_time, :end_time, "
                ":reason, :is_recurring, :day_of_week, :created_at)"
            ), {**row, 'start_time': parse_dt(row['start_time']),
                'end_time': parse_dt(row['end_time']),
                'created_at': parse_dt(row['created_at'])})

        # Restore soldier_home_leaves
        for row in data.get('soldier_home_leaves', []):
            db.session.execute(db.text(
                "INSERT INTO soldier_home_leaves (id, soldier_id, start_time, end_time, "
                "reason, created_at) "
                "VALUES (:id, :soldier_id, :start_time, :end_time, :reason, :created_at)"
            ), {**row, 'start_time': parse_dt(row['start_time']),
                'end_time': parse_dt(row['end_time']),
                'created_at': parse_dt(row['created_at'])})

        # Restore shift_templates
        for row in data.get('shift_templates', []):
            db.session.execute(db.text(
                "INSERT INTO shift_templates (id, post_id, day_of_week, start_hour, end_hour, "
                "shift_type, is_active) "
                "VALUES (:id, :post_id, :day_of_week, :start_hour, :end_hour, "
                ":shift_type, :is_active)"
            ), {**row, 'start_hour': parse_time(row['start_hour']),
                'end_hour': parse_time(row['end_hour'])})

        # Restore shifts (first pass without source_shift_id)
        for row in data.get('shifts', []):
            db.session.execute(db.text(
                "INSERT INTO shifts (id, post_id, shift_type, start_time, end_time, date, "
                "is_locked, notes, created_at, source_shift_id) "
                "VALUES (:id, :post_id, :shift_type, :start_time, :end_time, :date, "
                ":is_locked, :notes, :created_at, NULL)"
            ), {**row, 'start_time': parse_dt(row['start_time']),
                'end_time': parse_dt(row['end_time']),
                'date': parse_date(row['date']),
                'created_at': parse_dt(row['created_at'])})
        # Second pass: set source_shift_id
        for row in data.get('shifts', []):
            if row.get('source_shift_id'):
                db.session.execute(db.text(
                    "UPDATE shifts SET source_shift_id = :source_shift_id WHERE id = :id"
                ), {'id': row['id'], 'source_shift_id': row['source_shift_id']})

        # Restore shift_assignments
        for row in data.get('shift_assignments', []):
            db.session.execute(db.text(
                "INSERT INTO shift_assignments (id, shift_id, soldier_id, assigned_by, "
                "assigned_at, status, is_draft) "
                "VALUES (:id, :shift_id, :soldier_id, :assigned_by, :assigned_at, :status, :is_draft)"
            ), {**row, 'assigned_at': parse_dt(row['assigned_at']),
                'is_draft': row.get('is_draft', False)})

        db.session.commit()
        return json.loads(snapshot.record_counts)

    def get_counts(self) -> dict:
        """Parse record_counts JSON."""
        return json.loads(self.record_counts) if self.record_counts else {}

    def __repr__(self):
        return f'<DbSnapshot {self.id} "{self.name}">'
