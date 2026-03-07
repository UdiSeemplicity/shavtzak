"""add mahlaka_configs table

Revision ID: bcb092d75bf9
Revises: a5b8f65bad64
Create Date: 2026-03-07 16:30:41.122804

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = 'bcb092d75bf9'
down_revision = 'a5b8f65bad64'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = inspect(bind)

    if 'mahlaka_configs' not in insp.get_table_names():
        op.create_table('mahlaka_configs',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('mahlaka_id', sa.Integer(), nullable=False),
            sa.Column('minimum_rest_hours', sa.Integer(), nullable=False, server_default='8'),
            sa.Column('history_window_days', sa.Integer(), nullable=False, server_default='11'),
            sa.Column('weight_total_shifts', sa.Float(), nullable=False, server_default='10.0'),
            sa.Column('weight_type_shifts', sa.Float(), nullable=False, server_default='5.0'),
            sa.Column('weight_rest_per_hour', sa.Float(), nullable=False, server_default='0.5'),
            sa.Column('weight_post_repeat', sa.Float(), nullable=False, server_default='8.0'),
            sa.Column('weight_post_concentration', sa.Float(), nullable=False, server_default='15.0'),
            sa.Column('weight_restricted_role', sa.Float(), nullable=False, server_default='30.0'),
            sa.Column('weight_tired_penalty', sa.Float(), nullable=False, server_default='50.0'),
            sa.Column('tiebreaker_max', sa.Float(), nullable=False, server_default='0.5'),
            sa.Column('concentration_threshold', sa.Integer(), nullable=False, server_default='85'),
            sa.Column('imbalance_threshold', sa.Integer(), nullable=False, server_default='3'),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(['mahlaka_id'], ['mahlakas.id'], name='fk_mahlaka_configs_mahlaka_id'),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('mahlaka_id', name='uq_mahlaka_configs_mahlaka_id'),
        )
        op.create_index('ix_mahlaka_configs_mahlaka_id', 'mahlaka_configs', ['mahlaka_id'])

    # Seed a default config row for every existing mahlaka
    result = bind.execute(sa.text("SELECT id FROM mahlakas"))
    for row in result:
        existing = bind.execute(
            sa.text("SELECT COUNT(*) FROM mahlaka_configs WHERE mahlaka_id = :mid"),
            {'mid': row[0]}
        ).scalar()
        if existing == 0:
            bind.execute(
                sa.text("INSERT INTO mahlaka_configs (mahlaka_id, minimum_rest_hours, history_window_days, "
                         "weight_total_shifts, weight_type_shifts, weight_rest_per_hour, weight_post_repeat, "
                         "weight_post_concentration, weight_restricted_role, weight_tired_penalty, tiebreaker_max, "
                         "concentration_threshold, imbalance_threshold, created_at, updated_at) "
                         "VALUES (:mid, 8, 11, 10.0, 5.0, 0.5, 8.0, 15.0, 30.0, 50.0, 0.5, 85, 3, NOW(), NOW())"),
                {'mid': row[0]}
            )


def downgrade():
    op.drop_index('ix_mahlaka_configs_mahlaka_id', table_name='mahlaka_configs')
    op.drop_table('mahlaka_configs')
