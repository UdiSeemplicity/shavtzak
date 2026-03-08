"""add roles table

Revision ID: f9a3b5c71d82
Revises: e8b2c4d67f91
Create Date: 2026-03-08 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = 'f9a3b5c71d82'
down_revision = 'e8b2c4d67f91'
branch_labels = None
depends_on = None


DEFAULT_ROLES = [
    ('soldier', 'חייל', 'soldier'),
    ('commander', 'מפקד', 'commander_officer'),
    ('officer', 'קצין', 'commander_officer'),
    ('driver', 'נהג', 'driver'),
    ('sambatz', 'סמבץ', 'soldier'),
]


def upgrade():
    bind = op.get_bind()
    insp = inspect(bind)

    if 'roles' not in insp.get_table_names():
        op.create_table('roles',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('key', sa.String(30), nullable=False),
            sa.Column('label', sa.String(50), nullable=False),
            sa.Column('requirement_slot', sa.String(30), nullable=False, server_default='soldier'),
            sa.Column('mahlaka_id', sa.Integer(), nullable=False),
            sa.ForeignKeyConstraint(['mahlaka_id'], ['mahlakas.id'], name='fk_roles_mahlaka_id'),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('key', 'mahlaka_id', name='uq_role_key_mahlaka'),
        )
        op.create_index('ix_roles_mahlaka_id', 'roles', ['mahlaka_id'])

    # Seed default roles for every existing mahlaka
    result = bind.execute(sa.text("SELECT id FROM mahlakas"))
    for row in result:
        mahlaka_id = row[0]
        existing = bind.execute(
            sa.text("SELECT COUNT(*) FROM roles WHERE mahlaka_id = :mid"),
            {'mid': mahlaka_id}
        ).scalar()
        if existing == 0:
            for key, label, slot in DEFAULT_ROLES:
                bind.execute(
                    sa.text("INSERT INTO roles (`key`, label, requirement_slot, mahlaka_id) "
                             "VALUES (:key, :label, :slot, :mid)"),
                    {'key': key, 'label': label, 'slot': slot, 'mid': mahlaka_id}
                )


def downgrade():
    op.drop_index('ix_roles_mahlaka_id', table_name='roles')
    op.drop_table('roles')
