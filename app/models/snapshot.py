import json
from datetime import date, datetime, timedelta
from app.extensions import db
from app.models.shift import Shift
from app.models.assignment import ShiftAssignment


class WeekSnapshot(db.Model):
    __tablename__ = 'week_snapshots'

    id = db.Column(db.Integer, primary_key=True)
    week_start = db.Column(db.Date, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    trigger = db.Column(db.String(50), nullable=False)  # 'generate', 'auto_assign', 'clear'
    data = db.Column(db.Text, nullable=False)  # JSON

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

        # Map old source_shift times to new shift IDs
        shift_time_map = {}  # (post_id, start_time) -> new shift id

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

            shift_time_map[(item['post_id'], item['start_time'])] = shift.id

            for a_data in item['assignments']:
                assignment = ShiftAssignment(
                    shift_id=shift.id,
                    soldier_id=a_data['soldier_id'],
                    assigned_by=a_data['assigned_by'],
                    status=a_data['status'],
                )
                db.session.add(assignment)

        # Now restore standby shifts
        for item in standby_items:
            shift = Shift(
                post_id=item['post_id'],
                shift_type='standby',
                start_time=datetime.fromisoformat(item['start_time']),
                end_time=datetime.fromisoformat(item['end_time']),
                date=date.fromisoformat(item['date']),
                is_locked=item['is_locked'],
            )
            db.session.add(shift)
            db.session.flush()

            for a_data in item['assignments']:
                assignment = ShiftAssignment(
                    shift_id=shift.id,
                    soldier_id=a_data['soldier_id'],
                    assigned_by=a_data['assigned_by'],
                    status=a_data['status'],
                )
                db.session.add(assignment)

        db.session.commit()
        return len(data)
