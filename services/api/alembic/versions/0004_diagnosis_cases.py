"""Store diagnosis cases and report revisions."""

import sqlalchemy as sa
from alembic import op

revision = "0004_diagnosis_cases"
down_revision = "0003_source_spans"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "diagnosis_cases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("base_id", sa.Integer(), sa.ForeignKey("knowledge_bases.id"), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "diagnosis_runs",
        sa.Column("case_id", sa.String(36), sa.ForeignKey("diagnosis_cases.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("report", sa.JSON(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("diagnosis_runs")
    op.drop_table("diagnosis_cases")
