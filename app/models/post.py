import json
from datetime import datetime, time, timezone
from app.extensions import db


# Hebrew labels for soldier roles
ROLE_LABELS = {
    'soldier': 'חייל',
    'commander': 'מפקד',
    'officer': 'קצין',
    'driver': 'נהג',
    'sarsap': 'סרספ',
    'sambatz': 'סמבץ',
}

# Hebrew labels for requirement roles
REQUIREMENT_ROLE_LABELS = {
    'driver': 'נהגים',
    'commander_officer': 'מפקדים/קצינים',
    'soldier': 'חיילים',
}

# Maps a requirement role to the set of soldier roles that can fill it
REQUIREMENT_ROLE_MAP = {
    'driver': {'driver'},
    'commander_officer': {'commander', 'officer'},
    'soldier': {'soldier', 'driver', 'sarsap'},  # מפקד/קצין/סמבץ excluded from soldier slot
}

# Legacy: hardcoded role-post exclusions (used by V1 engine + _ensure_minimum_coverage)
# V2 engine uses per-post excluded_roles column instead
ROLE_POST_EXCLUSIONS = {
    'commander': 'ש״ג',  # מפקד לא יכול להיות בש״ג
    'officer': 'ש״ג',    # קצין לא יכול להיות בש״ג
}


class Post(db.Model):
    __tablename__ = 'posts'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    mahlaka_id = db.Column(db.Integer, db.ForeignKey('mahlakas.id'), nullable=False, index=True)
    post_type = db.Column(db.String(20), nullable=False)  # 'guard' or 'patrol'
    description = db.Column(db.Text)
    soldiers_required = db.Column(db.Integer, nullable=False, default=1)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))

    # Shift generation: cycle start time + duration per shift (hours)
    shift_duration_hours = db.Column(db.Integer, nullable=False, default=4)
    shift_start_time = db.Column(db.Time, nullable=False, default=time(6, 0))  # default 06:00

    # When True, generating shifts for this patrol also creates standby (כוננות) shifts
    generates_standby = db.Column(db.Boolean, nullable=False, default=False)

    # JSON list of role keys excluded from this post, e.g. ["commander","officer"]
    excluded_roles_json = db.Column('excluded_roles', db.Text, nullable=False,
                                     default='[]', server_default='[]')

    shifts = db.relationship('Shift', back_populates='post')
    templates = db.relationship('ShiftTemplate', back_populates='post')
    role_requirements = db.relationship('PostRoleRequirement', back_populates='post',
                                        cascade='all, delete-orphan')

    @property
    def excluded_roles(self):
        """Return excluded roles as a Python list."""
        try:
            return json.loads(self.excluded_roles_json) if self.excluded_roles_json else []
        except (json.JSONDecodeError, TypeError):
            return []

    @excluded_roles.setter
    def excluded_roles(self, value):
        """Set excluded roles from a Python list."""
        self.excluded_roles_json = json.dumps(value, ensure_ascii=False)

    @property
    def total_soldiers_required(self):
        """For patrol posts, sum of role requirements. For guard, use soldiers_required."""
        if self.post_type == 'patrol' and self.role_requirements:
            return sum(r.count for r in self.role_requirements)
        return self.soldiers_required

    def __repr__(self):
        return f'<Post {self.name} ({self.post_type})>'


class PostRoleRequirement(db.Model):
    __tablename__ = 'post_role_requirements'

    id = db.Column(db.Integer, primary_key=True)
    post_id = db.Column(db.Integer, db.ForeignKey('posts.id'), nullable=False)
    role = db.Column(db.String(20), nullable=False)  # 'driver', 'commander_officer', 'soldier'
    count = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        db.UniqueConstraint('post_id', 'role', name='uq_post_role'),
    )

    post = db.relationship('Post', back_populates='role_requirements')

    def __repr__(self):
        return f'<PostRoleRequirement post={self.post_id} role={self.role} count={self.count}>'
