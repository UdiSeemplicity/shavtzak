"""add restricted_to_post_id to soldiers

Revision ID: c3a1f7e82d45
Revises: bcb092d75bf9
Create Date: 2026-03-07 19:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = 'c3a1f7e82d45'
down_revision = 'bcb092d75bf9'
branch_labels = None
depends_on = None


def _column_exists(table, column):
    bind = op.get_bind()
    insp = inspect(bind)
    columns = [c['name'] for c in insp.get_columns(table)]
    return column in columns


def upgrade():
    if not _column_exists('soldiers', 'restricted_to_post_id'):
        op.add_column('soldiers', sa.Column('restricted_to_post_id', sa.Integer(), nullable=True))
        op.create_foreign_key(
            'fk_soldiers_restricted_to_post',
            'soldiers', 'posts',
            ['restricted_to_post_id'], ['id']
        )


def downgrade():
    if _column_exists('soldiers', 'restricted_to_post_id'):
        op.drop_constraint('fk_soldiers_restricted_to_post', 'soldiers', type_='foreignkey')
        op.drop_column('soldiers', 'restricted_to_post_id')
