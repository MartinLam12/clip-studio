"""clips.layout_json: the layout decision, its reason and the face check's frame times.

docs/SPEC.md "Layout decision": store frame times, decision and reason on the
clip (W4-L1).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.add_column(sa.Column("layout_json", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("clips") as batch:
        batch.drop_column("layout_json")
