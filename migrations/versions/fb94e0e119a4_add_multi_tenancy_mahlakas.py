"""add multi-tenancy mahlakas

Revision ID: fb94e0e119a4
Revises: 0b68c0b6f9ab
Create Date: 2026-03-07 15:35:49.345247

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = 'fb94e0e119a4'
down_revision = '0b68c0b6f9ab'
branch_labels = None
depends_on = None


def _table_exists(bind, table_name):
    """Check if a table exists in the database."""
    insp = inspect(bind)
    return table_name in insp.get_table_names()


def _column_exists(bind, table_name, column_name):
    """Check if a column exists in a table."""
    insp = inspect(bind)
    columns = [c['name'] for c in insp.get_columns(table_name)]
    return column_name in columns


def upgrade():
    bind = op.get_bind()

    # 1. Create mahlakas table (if not already created from partial run)
    if not _table_exists(bind, 'mahlakas'):
        op.create_table('mahlakas',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('name', sa.String(length=100), nullable=False),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('1')),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('name')
        )

    # 2. Insert default mahlaka if not already there
    result = bind.execute(sa.text("SELECT COUNT(*) FROM mahlakas WHERE id = 1"))
    if result.scalar() == 0:
        op.execute("INSERT INTO mahlakas (id, name, is_active) VALUES (1, 'default', 1)")

    # Fix PK sequence after manual id insert (PostgreSQL only)
    if bind.dialect.name == 'postgresql':
        op.execute("SELECT setval('mahlakas_id_seq', (SELECT MAX(id) FROM mahlakas))")

    # 3. Add mahlaka_id as NULLABLE first (skip if already added from partial run)
    for table in ['users', 'soldiers', 'posts', 'db_snapshots', 'week_snapshots']:
        if not _column_exists(bind, table, 'mahlaka_id'):
            op.add_column(table, sa.Column('mahlaka_id', sa.Integer(), nullable=True))

    # 4. Backfill all existing rows to the default mahlaka
    for table in ['users', 'soldiers', 'posts', 'db_snapshots', 'week_snapshots']:
        op.execute(f"UPDATE {table} SET mahlaka_id = 1 WHERE mahlaka_id IS NULL")

    # 5. Make columns NOT NULL and add FK + index
    for table in ['users', 'soldiers', 'posts', 'db_snapshots', 'week_snapshots']:
        op.alter_column(table, 'mahlaka_id', nullable=False, existing_type=sa.Integer())
        op.create_foreign_key(
            f'fk_{table}_mahlaka_id', table, 'mahlakas',
            ['mahlaka_id'], ['id']
        )
        op.create_index(f'ix_{table}_mahlaka_id', table, ['mahlaka_id'])


def downgrade():
    for table in ['week_snapshots', 'users', 'soldiers', 'posts', 'db_snapshots']:
        op.drop_constraint(f'fk_{table}_mahlaka_id', table, type_='foreignkey')
        op.drop_index(f'ix_{table}_mahlaka_id', table_name=table)
        op.drop_column(table, 'mahlaka_id')

    op.drop_table('mahlakas')
