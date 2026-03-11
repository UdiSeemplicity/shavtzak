"""change home leaves from date to datetime

Revision ID: 33014ce8bc30
Revises: 8c9076145181
Create Date: 2026-03-10 18:19:44.644857

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '33014ce8bc30'
down_revision = '8c9076145181'
branch_labels = None
depends_on = None


def upgrade():
    # Rename Date columns and alter type to DateTime in PostgreSQL
    bind = op.get_bind()

    # Add new DateTime columns (nullable initially)
    op.add_column('soldier_home_leaves', sa.Column('start_time', sa.DateTime(), nullable=True))
    op.add_column('soldier_home_leaves', sa.Column('end_time', sa.DateTime(), nullable=True))

    # Copy data: start_date → start_time (at 00:00), end_date → end_time (at 23:59)
    if bind.dialect.name == 'mysql':
        bind.execute(sa.text(
            "UPDATE soldier_home_leaves "
            "SET start_time = CAST(start_date AS DATETIME), "
            "    end_time = CAST(CONCAT(end_date, ' 23:59:00') AS DATETIME)"
        ))
    else:
        bind.execute(sa.text(
            "UPDATE soldier_home_leaves "
            "SET start_time = start_date::timestamp, "
            "    end_time = end_date::timestamp + interval '23 hours 59 minutes'"
        ))

    # Make non-nullable (existing_type required for MySQL)
    op.alter_column('soldier_home_leaves', 'start_time', nullable=False, existing_type=sa.DateTime())
    op.alter_column('soldier_home_leaves', 'end_time', nullable=False, existing_type=sa.DateTime())

    # Drop old columns and index
    with op.batch_alter_table('soldier_home_leaves', schema=None) as batch_op:
        batch_op.drop_index('ix_soldier_home_leaves_dates')
        batch_op.drop_column('start_date')
        batch_op.drop_column('end_date')


def downgrade():
    bind = op.get_bind()

    # Add Date columns back
    op.add_column('soldier_home_leaves', sa.Column('start_date', sa.Date(), nullable=True))
    op.add_column('soldier_home_leaves', sa.Column('end_date', sa.Date(), nullable=True))

    # Copy data back
    if bind.dialect.name == 'mysql':
        bind.execute(sa.text(
            "UPDATE soldier_home_leaves "
            "SET start_date = DATE(start_time), end_date = DATE(end_time)"
        ))
    else:
        bind.execute(sa.text(
            "UPDATE soldier_home_leaves "
            "SET start_date = start_time::date, end_date = end_time::date"
        ))

    op.alter_column('soldier_home_leaves', 'start_date', nullable=False, existing_type=sa.Date())
    op.alter_column('soldier_home_leaves', 'end_date', nullable=False, existing_type=sa.Date())

    with op.batch_alter_table('soldier_home_leaves', schema=None) as batch_op:
        batch_op.create_index('ix_soldier_home_leaves_dates', ['start_date', 'end_date'], unique=False)
        batch_op.drop_column('end_time')
        batch_op.drop_column('start_time')
