"""add pending_approval to week_snapshots

Revision ID: e8b2c4d67f91
Revises: d4e7f9a23b56
Create Date: 2026-03-08 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = 'e8b2c4d67f91'
down_revision = 'd4e7f9a23b56'
branch_labels = None
depends_on = None


def _column_exists(table, column):
    bind = op.get_bind()
    insp = inspect(bind)
    columns = [c['name'] for c in insp.get_columns(table)]
    return column in columns


def upgrade():
    if not _column_exists('week_snapshots', 'pending_approval'):
        op.add_column('week_snapshots',
            sa.Column('pending_approval', sa.Boolean(), nullable=False, server_default='0')
        )


def downgrade():
    if _column_exists('week_snapshots', 'pending_approval'):
        op.drop_column('week_snapshots', 'pending_approval')
