"""Add is_draft to assignments and generated_by_id to snapshots

Revision ID: 00d9553832e2
Revises: 45b2c5ddb271
Create Date: 2026-03-16 14:36:09.464186

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '00d9553832e2'
down_revision = '45b2c5ddb271'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('shift_assignments', schema=None) as batch_op:
        batch_op.add_column(sa.Column('is_draft', sa.Boolean(), server_default='0', nullable=False))

    with op.batch_alter_table('week_snapshots', schema=None) as batch_op:
        batch_op.add_column(sa.Column('generated_by_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key('fk_week_snapshots_generated_by', 'users', ['generated_by_id'], ['id'])


def downgrade():
    with op.batch_alter_table('week_snapshots', schema=None) as batch_op:
        batch_op.drop_constraint('fk_week_snapshots_generated_by', type_='foreignkey')
        batch_op.drop_column('generated_by_id')

    with op.batch_alter_table('shift_assignments', schema=None) as batch_op:
        batch_op.drop_column('is_draft')
