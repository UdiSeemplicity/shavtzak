from datetime import date, datetime, timezone
from app.extensions import db


class Soldier(db.Model):
    __tablename__ = 'soldiers'

    id = db.Column(db.Integer, primary_key=True)
    first_name = db.Column(db.String(50), nullable=False)
    last_name = db.Column(db.String(50), nullable=False)
    mahlaka_id = db.Column(db.Integer, db.ForeignKey('mahlakas.id'), nullable=False, index=True)
    phone = db.Column(db.String(20))
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    is_available = db.Column(db.Boolean, nullable=False, default=True)
    is_at_home = db.Column(db.Boolean, nullable=False, default=False)
    role = db.Column(db.String(20), nullable=False, default='soldier')
    restricted_to_post_id = db.Column(db.Integer, db.ForeignKey('posts.id'), nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, unique=True)
    notes = db.Column(db.Text)
    onboarding_until = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc),
                           onupdate=lambda: datetime.now(timezone.utc))

    constraints = db.relationship('SoldierConstraint', back_populates='soldier', cascade='all, delete-orphan')
    home_leaves = db.relationship('SoldierHomeLeave', back_populates='soldier', cascade='all, delete-orphan')
    assignments = db.relationship('ShiftAssignment', back_populates='soldier')
    restricted_to_post = db.relationship('Post', foreign_keys=[restricted_to_post_id])
    user = db.relationship('User', backref=db.backref('soldier', uselist=False), foreign_keys=[user_id])

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    def __repr__(self):
        return f'<Soldier {self.id}: {self.full_name}>'


class SoldierConstraint(db.Model):
    __tablename__ = 'soldier_constraints'

    id = db.Column(db.Integer, primary_key=True)
    soldier_id = db.Column(db.Integer, db.ForeignKey('soldiers.id'), nullable=False)
    constraint_type = db.Column(db.String(20), nullable=False)
    start_time = db.Column(db.DateTime, nullable=False)
    end_time = db.Column(db.DateTime, nullable=False)
    reason = db.Column(db.String(200))
    is_recurring = db.Column(db.Boolean, nullable=False, default=False)
    day_of_week = db.Column(db.Integer)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    soldier = db.relationship('Soldier', back_populates='constraints')

    def __repr__(self):
        return f'<Constraint {self.constraint_type} for soldier {self.soldier_id}>'


class SoldierHomeLeave(db.Model):
    """Tracks home leave periods (multi-day absences) with timestamps.

    Separate from SoldierConstraint which handles short blocks.
    Both use DateTime, but home leave is conceptually for longer absences
    (going home for days/weeks) while constraints handle hour-level blocks.
    """
    __tablename__ = 'soldier_home_leaves'

    id = db.Column(db.Integer, primary_key=True)
    soldier_id = db.Column(db.Integer, db.ForeignKey('soldiers.id'), nullable=False, index=True)
    start_time = db.Column(db.DateTime, nullable=False)
    end_time = db.Column(db.DateTime, nullable=False)
    reason = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    soldier = db.relationship('Soldier', back_populates='home_leaves')

    def __repr__(self):
        return f'<HomeLeave soldier={self.soldier_id} {self.start_time}-{self.end_time}>'


def refresh_is_at_home(soldier):
    """Update soldier.is_at_home based on active home leave records."""
    now = datetime.now()
    active_leave = SoldierHomeLeave.query.filter(
        SoldierHomeLeave.soldier_id == soldier.id,
        SoldierHomeLeave.start_time <= now,
        SoldierHomeLeave.end_time >= now,
    ).first()
    soldier.is_at_home = active_leave is not None


def batch_refresh_at_home():
    """Batch update: auto-return soldiers whose home leave has ended.

    Call this on page loads to handle time transitions.
    """
    now = datetime.now()
    # Find soldiers with an active leave covering right now
    active_leave_soldier_ids = db.session.query(SoldierHomeLeave.soldier_id).filter(
        SoldierHomeLeave.start_time <= now,
        SoldierHomeLeave.end_time >= now,
    ).scalar_subquery()

    Soldier.query.filter(
        Soldier.is_at_home == True,
        ~Soldier.id.in_(active_leave_soldier_ids),
    ).update({Soldier.is_at_home: False}, synchronize_session='fetch')

    # Also mark soldiers as at_home if they have an active leave but aren't flagged
    Soldier.query.filter(
        Soldier.is_at_home == False,
        Soldier.id.in_(active_leave_soldier_ids),
    ).update({Soldier.is_at_home: True}, synchronize_session='fetch')

    db.session.commit()
