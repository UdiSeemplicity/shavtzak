"""add base location to mahlaka_configs

Revision ID: b2d4f6a8c012
Revises: a1c3d5e7f901
Create Date: 2026-03-08 18:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = 'b2d4f6a8c012'
down_revision = 'a1c3d5e7f901'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = inspect(bind)
    columns = [c['name'] for c in insp.get_columns('mahlaka_configs')]

    if 'base_latitude' not in columns:
        op.add_column('mahlaka_configs',
            sa.Column('base_latitude', sa.Float(), nullable=False, server_default='31.25'))
    if 'base_longitude' not in columns:
        op.add_column('mahlaka_configs',
            sa.Column('base_longitude', sa.Float(), nullable=False, server_default='34.79'))


def downgrade():
    op.drop_column('mahlaka_configs', 'base_longitude')
    op.drop_column('mahlaka_configs', 'base_latitude')
