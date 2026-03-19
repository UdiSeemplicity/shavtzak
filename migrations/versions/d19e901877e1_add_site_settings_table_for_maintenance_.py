"""Add site_settings table for maintenance mode

Revision ID: d19e901877e1
Revises: 00d9553832e2
Create Date: 2026-03-19 05:13:37.146764

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd19e901877e1'
down_revision = '00d9553832e2'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('site_settings',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('maintenance_mode', sa.Boolean(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade():
    op.drop_table('site_settings')
