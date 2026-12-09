"""Retain individual execution attempts and support durable cancellation."""

from alembic import op

revision = "0006_agent_reliability"
down_revision = "0005_agent_harness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE agent_checkpoint.runs ADD COLUMN cancel_requested boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE agent_checkpoint.runs DROP CONSTRAINT runs_status_check")
    op.execute("""
        ALTER TABLE agent_checkpoint.runs ADD CONSTRAINT runs_status_check
        CHECK (status IN ('CREATED','RUNNING','INTERRUPTED','RECOVERABLE','COMPLETED','FAILED','CANCELLED'))
    """)
    op.execute("ALTER TABLE agent_checkpoint.tool_calls ADD COLUMN error_category text")
    op.execute("""
        CREATE TABLE agent_checkpoint.tool_attempts (
            run_id uuid NOT NULL, call_id text NOT NULL, number integer NOT NULL CHECK (number > 0),
            attempt_id uuid NOT NULL, started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            completed_at timestamptz, metadata jsonb NOT NULL,
            PRIMARY KEY (run_id, call_id, number),
            FOREIGN KEY (run_id, call_id) REFERENCES agent_checkpoint.tool_calls(run_id, call_id) ON DELETE CASCADE
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE agent_checkpoint.tool_attempts")
    op.execute("ALTER TABLE agent_checkpoint.tool_calls DROP COLUMN error_category")
    op.execute("ALTER TABLE agent_checkpoint.runs DROP CONSTRAINT runs_status_check")
    op.execute("UPDATE agent_checkpoint.runs SET status='FAILED' WHERE status='CANCELLED'")
    op.execute("""
        ALTER TABLE agent_checkpoint.runs ADD CONSTRAINT runs_status_check
        CHECK (status IN ('CREATED','RUNNING','INTERRUPTED','RECOVERABLE','COMPLETED','FAILED'))
    """)
    op.execute("ALTER TABLE agent_checkpoint.runs DROP COLUMN cancel_requested")
