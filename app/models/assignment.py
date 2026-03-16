from datetime import datetime, timezone
from app.extensions import db


class ShiftAssignment(db.Model):
    __tablename__ = 'shift_assignments'

    id = db.Column(db.Integer, primary_key=True)
    shift_id = db.Column(db.Integer, db.ForeignKey('shifts.id'), nullable=False)
    soldier_id = db.Column(db.Integer, db.ForeignKey('soldiers.id'), nullable=False)
    assigned_by = db.Column(db.String(20), nullable=False, default='auto')
    assigned_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    status = db.Column(db.String(20), nullable=False, default='assigned')
    is_draft = db.Column(db.Boolean, nullable=False, default=False, server_default='0')

    __table_args__ = (
        db.UniqueConstraint('shift_id', 'soldier_id', name='uq_shift_soldier'),
    )

    shift = db.relationship('Shift', back_populates='assignments')
    soldier = db.relationship('Soldier', back_populates='assignments')

    def __repr__(self):
        return f'<Assignment shift={self.shift_id} soldier={self.soldier_id}>'
