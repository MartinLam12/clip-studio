"""streamer_profiles.confirmed: a draft profile is not used for packaging.

docs/TASKS.md W2-P1 saves proposed rectangles as a draft (``confirmed=false``)
until a person checks them on the profile page (W2-P2).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("streamer_profiles") as batch:
        batch.add_column(sa.Column("confirmed", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    with op.batch_alter_table("streamer_profiles") as batch:
        batch.drop_column("confirmed")
