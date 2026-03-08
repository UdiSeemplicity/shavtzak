"""add latitude/longitude to posts

Revision ID: c4e6f8a0b234
Revises: b2d4f6a8c012
Create Date: 2026-03-08 22:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = 'c4e6f8a0b234'
down_revision = 'b2d4f6a8c012'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = inspect(bind)
    columns = [c['name'] for c in insp.get_columns('posts')]

    if 'latitude' not in columns:
        op.add_column('posts',
            sa.Column('latitude', sa.Float(), nullable=True))
    if 'longitude' not in columns:
        op.add_column('posts',
            sa.Column('longitude', sa.Float(), nullable=True))


def downgrade():
    op.drop_column('posts', 'longitude')
    op.drop_column('posts', 'latitude')
