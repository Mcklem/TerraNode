"""add_battery_history

Revision ID: a1b2c3d4e5f6
Revises: eb7b8260f9fe
Create Date: 2026-11-26 11:35:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a1b2c3d4e5f6'
down_revision: Union[str, Sequence[str], None] = 'eb7b8260f9fe'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create battery_history table and composite index."""
    op.create_table(
        'battery_history',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('timestamp', sa.Float(), nullable=False),
        sa.Column('battery_id', sa.String(length=64), nullable=False),
        sa.Column('provider', sa.String(length=32), nullable=False),
        sa.Column('soc_percent', sa.Float(), nullable=False),
        sa.Column('voltage_v', sa.Float(), nullable=False),
        sa.Column('current_a', sa.Float(), nullable=False, server_default='0.0'),
        sa.Column('power_w', sa.Float(), nullable=False, server_default='0.0'),
        sa.Column('remaining_ah', sa.Float(), nullable=True),
        sa.Column('temperature_c', sa.Float(), nullable=True),
        sa.Column('cell_min_mv', sa.Integer(), nullable=True),
        sa.Column('cell_max_mv', sa.Integer(), nullable=True),
        sa.Column('cell_delta_mv', sa.Integer(), nullable=True),
        sa.Column('charge_state', sa.String(length=16), nullable=False, server_default='idle'),
        sa.Column('has_fault', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('protection_mask', sa.Integer(), nullable=False, server_default='0'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_bat_hist_id_ts', 'battery_history', ['battery_id', 'timestamp'], unique=False)
    op.create_index(op.f('ix_battery_history_battery_id'), 'battery_history', ['battery_id'], unique=False)
    op.create_index(op.f('ix_battery_history_timestamp'), 'battery_history', ['timestamp'], unique=False)


def downgrade() -> None:
    """Drop battery_history table."""
    op.drop_index(op.f('ix_battery_history_timestamp'), table_name='battery_history')
    op.drop_index(op.f('ix_battery_history_battery_id'), table_name='battery_history')
    op.drop_index('idx_bat_hist_id_ts', table_name='battery_history')
    op.drop_table('battery_history')
