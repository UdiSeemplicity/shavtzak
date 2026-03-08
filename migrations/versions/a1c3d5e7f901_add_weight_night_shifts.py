"""add weight_night_shifts to mahlaka_configs

Revision ID: a1c3d5e7f901
Revises: f9a3b5c71d82
Create Date: 2026-03-08 15:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = 'a1c3d5e7f901'
down_revision = 'f9a3b5c71d82'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = inspect(bind)
    columns = [c['name'] for c in insp.get_columns('mahlaka_configs')]

    if 'weight_night_shifts' not in columns:
        op.add_column('mahlaka_configs',
            sa.Column('weight_night_shifts', sa.Float(), nullable=False, server_default='8.0'))


def downgrade():
    op.drop_column('mahlaka_configs', 'weight_night_shifts')
