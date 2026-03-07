"""add standby_counts_as_rest to mahlaka_configs

Revision ID: d4e7f9a23b56
Revises: c3a1f7e82d45
Create Date: 2026-03-07 23:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = 'd4e7f9a23b56'
down_revision = 'c3a1f7e82d45'
branch_labels = None
depends_on = None


def _column_exists(table, column):
    bind = op.get_bind()
    insp = inspect(bind)
    columns = [c['name'] for c in insp.get_columns(table)]
    return column in columns


def upgrade():
    if not _column_exists('mahlaka_configs', 'standby_counts_as_rest'):
        op.add_column('mahlaka_configs',
            sa.Column('standby_counts_as_rest', sa.Boolean(), nullable=False, server_default='0')
        )


def downgrade():
    if _column_exists('mahlaka_configs', 'standby_counts_as_rest'):
        op.drop_column('mahlaka_configs', 'standby_counts_as_rest')
