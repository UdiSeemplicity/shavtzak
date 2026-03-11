from app.extensions import db


# Default roles seeded for every new mahlaka
DEFAULT_ROLES = [
    {'key': 'soldier', 'label': 'חייל', 'requirement_slot': 'soldier'},
    {'key': 'commander', 'label': 'מפקד', 'requirement_slot': 'commander_officer'},
    {'key': 'officer', 'label': 'קצין', 'requirement_slot': 'commander_officer'},
    {'key': 'driver', 'label': 'נהג', 'requirement_slot': 'driver'},
    {'key': 'sarsap', 'label': 'סרספ', 'requirement_slot': 'soldier'},
    {'key': 'sambatz', 'label': 'סמבץ', 'requirement_slot': 'soldier'},
]


class Role(db.Model):
    __tablename__ = 'roles'

    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(30), nullable=False)
    label = db.Column(db.String(50), nullable=False)
    requirement_slot = db.Column(db.String(30), nullable=False, default='soldier')
    mahlaka_id = db.Column(db.Integer, db.ForeignKey('mahlakas.id'), nullable=False, index=True)

    __table_args__ = (
        db.UniqueConstraint('key', 'mahlaka_id', name='uq_role_key_mahlaka'),
    )

    def __repr__(self):
        return f'<Role {self.key} ({self.label})>'


def get_role_labels(mahlaka_id):
    """Return {key: label} dict for a mahlaka. Falls back to defaults if none in DB."""
    roles = Role.query.filter_by(mahlaka_id=mahlaka_id).all()
    if not roles:
        seed_default_roles(mahlaka_id)
        roles = Role.query.filter_by(mahlaka_id=mahlaka_id).all()
    return {r.key: r.label for r in roles}


def get_roles_list(mahlaka_id):
    """Return list of Role objects for a mahlaka."""
    roles = Role.query.filter_by(mahlaka_id=mahlaka_id).order_by(Role.label).all()
    if not roles:
        seed_default_roles(mahlaka_id)
        roles = Role.query.filter_by(mahlaka_id=mahlaka_id).order_by(Role.label).all()
    return roles


def get_role_map(mahlaka_id):
    """Build REQUIREMENT_ROLE_MAP dynamically from DB.

    Returns {slot: {role_keys...}} e.g.:
        {'driver': {'driver'}, 'commander_officer': {'commander', 'officer'}, 'soldier': {'soldier', ...}}
    The 'soldier' slot includes ALL non-sambatz roles (any role can fill a generic slot).
    """
    roles = Role.query.filter_by(mahlaka_id=mahlaka_id).all()
    if not roles:
        seed_default_roles(mahlaka_id)
        roles = Role.query.filter_by(mahlaka_id=mahlaka_id).all()

    role_map = {'driver': set(), 'commander_officer': set(), 'soldier': set()}
    for r in roles:
        if r.requirement_slot in role_map:
            role_map[r.requirement_slot].add(r.key)
        # Only soldier-slot roles and drivers can fill the generic 'soldier' slot.
        # commander_officer roles (מפקד/קצין) and sambatz are excluded.
        if r.requirement_slot in ('soldier', 'driver') and r.key != 'sambatz':
            role_map['soldier'].add(r.key)
    return role_map


def seed_default_roles(mahlaka_id):
    """Create default roles for a mahlaka if none exist."""
    existing = Role.query.filter_by(mahlaka_id=mahlaka_id).count()
    if existing > 0:
        return
    for rd in DEFAULT_ROLES:
        db.session.add(Role(
            key=rd['key'],
            label=rd['label'],
            requirement_slot=rd['requirement_slot'],
            mahlaka_id=mahlaka_id,
        ))
    db.session.commit()
