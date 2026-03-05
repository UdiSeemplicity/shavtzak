from datetime import datetime, timezone
from app.extensions import db


class Shift(db.Model):
    __tablename__ = 'shifts'

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('posts.id'), nullable=False)
    shift_type = db.Column(db.String(20), nullable=False)  # 'guard', 'patrol', or 'standby'
    start_time = db.Column(db.DateTime, nullable=False)
    end_time = db.Column(db.DateTime, nullable=False)
    date = db.Column(db.Date, nullable=False, index=True)
    is_locked = db.Column(db.Boolean, nullable=False, default=False)
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    # For standby shifts: links to the patrol shift whose soldiers form this standby squad
    source_shift_id = db.Column(db.Integer, db.ForeignKey('shifts.id', ondelete='SET NULL'), nullable=True)

    __table_args__ = (
        db.Index('ix_shifts_date_post', 'date', 'post_id'),
    )

    post = db.relationship('Post', back_populates='shifts')
    assignments = db.relationship('ShiftAssignment', back_populates='shift', cascade='all, delete-orphan')
    source_shift = db.relationship('Shift', remote_side=[id], foreign_keys=[source_shift_id])

    @property
    def is_night_shift(self):
        return self.start_time.hour >= 22 or self.start_time.hour < 6

    def __repr__(self):
        return f'<Shift {self.shift_type} at {self.post_id} on {self.date}>'


class ShiftTemplate(db.Model):
    __tablename__ = 'shift_templates'

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('posts.id'), nullable=False)
    day_of_week = db.Column(db.Integer, nullable=False)  # 0=Monday..6=Sunday
    start_hour = db.Column(db.Time, nullable=False)
    end_hour = db.Column(db.Time, nullable=False)
    shift_type = db.Column(db.String(20), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)

    post = db.relationship('Post', back_populates='templates')

    def __repr__(self):
        return f'<ShiftTemplate day={self.day_of_week} {self.start_hour}-{self.end_hour}>'
