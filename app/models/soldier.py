from datetime import datetime, timezone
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
    notes = db.Column(db.Text)
    onboarding_until = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc),
                           onupdate=lambda: datetime.now(timezone.utc))

    constraints = db.relationship('SoldierConstraint', back_populates='soldier', cascade='all, delete-orphan')
    assignments = db.relationship('ShiftAssignment', back_populates='soldier')
    restricted_to_post = db.relationship('Post', foreign_keys=[restricted_to_post_id])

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
