"""remove weather location columns

Revision ID: d5f7a9b1c345
Revises: c4e6f8a0b234
Create Date: 2026-03-08 23:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = 'd5f7a9b1c345'
down_revision = 'c4e6f8a0b234'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = inspect(bind)

    # Drop from posts
    post_columns = [c['name'] for c in insp.get_columns('posts')]
    if 'latitude' in post_columns:
        op.drop_column('posts', 'latitude')
    if 'longitude' in post_columns:
        op.drop_column('posts', 'longitude')

    # Drop from mahlaka_configs
    config_columns = [c['name'] for c in insp.get_columns('mahlaka_configs')]
    if 'base_latitude' in config_columns:
        op.drop_column('mahlaka_configs', 'base_latitude')
    if 'base_longitude' in config_columns:
        op.drop_column('mahlaka_configs', 'base_longitude')


def downgrade():
    op.add_column('mahlaka_configs',
        sa.Column('base_latitude', sa.Float(), nullable=False, server_default='31.25'))
    op.add_column('mahlaka_configs',
        sa.Column('base_longitude', sa.Float(), nullable=False, server_default='34.79'))
    op.add_column('posts',
        sa.Column('latitude', sa.Float(), nullable=True))
    op.add_column('posts',
        sa.Column('longitude', sa.Float(), nullable=True))
