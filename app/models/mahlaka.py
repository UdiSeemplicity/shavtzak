from datetime import datetime, timezone
from app.extensions import db


class Mahlaka(db.Model):
    __tablename__ = 'mahlakas'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    # Relationships
    users = db.relationship('User', backref='mahlaka', lazy='dynamic')
    soldiers = db.relationship('Soldier', backref='mahlaka', lazy='dynamic')
    posts = db.relationship('Post', backref='mahlaka', lazy='dynamic')

    def __repr__(self):
        return f'<Mahlaka {self.id}: {self.name}>'
