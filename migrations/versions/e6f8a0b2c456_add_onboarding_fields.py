"""add onboarding fields

Revision ID: e6f8a0b2c456
Revises: d5f7a9b1c345
Create Date: 2026-03-08 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e6f8a0b2c456'
down_revision = 'd5f7a9b1c345'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('soldiers', schema=None) as batch_op:
        batch_op.add_column(sa.Column('onboarding_until', sa.DateTime(), nullable=True))

    with op.batch_alter_table('mahlaka_configs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('onboarding_duration_days', sa.Integer(), nullable=False, server_default=sa.text('7')))


def downgrade():
    with op.batch_alter_table('mahlaka_configs', schema=None) as batch_op:
        batch_op.drop_column('onboarding_duration_days')

    with op.batch_alter_table('soldiers', schema=None) as batch_op:
        batch_op.drop_column('onboarding_until')
