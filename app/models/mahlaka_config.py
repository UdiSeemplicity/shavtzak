from datetime import datetime, timezone
from app.extensions import db


# Default values — match the current hardcoded constants
DEFAULTS = {
    'minimum_rest_hours': 8,
    'history_window_days': 11,
    'weight_total_shifts': 10.0,
    'weight_type_shifts': 5.0,
    'weight_night_shifts': 8.0,
    'weight_rest_per_hour': 0.5,
    'weight_post_repeat': 8.0,
    'weight_post_concentration': 15.0,
    'weight_restricted_role': 30.0,
    'weight_tired_penalty': 50.0,
    'tiebreaker_max': 0.5,
    'concentration_threshold': 85,
    'imbalance_threshold': 3,
    'standby_counts_as_rest': False,
    'base_latitude': 31.25,
    'base_longitude': 34.79,
}


class MahlakaConfig(db.Model):
    __tablename__ = 'mahlaka_configs'

    id = db.Column(db.Integer, primary_key=True)
    mahlaka_id = db.Column(
        db.Integer, db.ForeignKey('mahlakas.id'),
        nullable=False, unique=True, index=True
    )

    # Scheduling parameters
    minimum_rest_hours = db.Column(db.Integer, nullable=False, default=8)
    history_window_days = db.Column(db.Integer, nullable=False, default=11)
    weight_total_shifts = db.Column(db.Float, nullable=False, default=10.0)
    weight_type_shifts = db.Column(db.Float, nullable=False, default=5.0)
    weight_night_shifts = db.Column(db.Float, nullable=False, default=8.0)
    weight_rest_per_hour = db.Column(db.Float, nullable=False, default=0.5)
    weight_post_repeat = db.Column(db.Float, nullable=False, default=8.0)
    weight_post_concentration = db.Column(db.Float, nullable=False, default=15.0)
    weight_restricted_role = db.Column(db.Float, nullable=False, default=30.0)
    weight_tired_penalty = db.Column(db.Float, nullable=False, default=50.0)
    tiebreaker_max = db.Column(db.Float, nullable=False, default=0.5)

    # Behavior flags
    standby_counts_as_rest = db.Column(db.Boolean, nullable=False, default=False)

    # Validation thresholds
    concentration_threshold = db.Column(db.Integer, nullable=False, default=85)
    imbalance_threshold = db.Column(db.Integer, nullable=False, default=3)

    # Base location (for weather display)
    base_latitude = db.Column(db.Float, nullable=False, default=31.25)
    base_longitude = db.Column(db.Float, nullable=False, default=34.79)

    created_at = db.Column(db.DateTime, nullable=False,
                           default=lambda: datetime.now(timezone.utc))
    updated_at = db.Column(db.DateTime, nullable=False,
                           default=lambda: datetime.now(timezone.utc),
                           onupdate=lambda: datetime.now(timezone.utc))

    # 1:1 relationship
    mahlaka = db.relationship('Mahlaka', backref=db.backref('config', uselist=False))

    def __repr__(self):
        return f'<MahlakaConfig mahlaka_id={self.mahlaka_id}>'


def get_config(mahlaka_id):
    """Get scheduling config for a mahlaka. Auto-creates with defaults if missing."""
    config = MahlakaConfig.query.filter_by(mahlaka_id=mahlaka_id).first()
    if config is None:
        config = MahlakaConfig(mahlaka_id=mahlaka_id)
        db.session.add(config)
        db.session.commit()
    return config
