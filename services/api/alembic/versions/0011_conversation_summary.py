"""Persist opt-in diagnostic messages and append-only rolling summaries."""
from alembic import op

revision = "0011_conversation_summary"
down_revision = "0010_parent_child"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE agent_checkpoint.conversation_messages (
            session_id uuid NOT NULL, phase int NOT NULL, body text NOT NULL,
            PRIMARY KEY(session_id, phase),
            FOREIGN KEY(session_id, phase) REFERENCES agent_checkpoint.human_turns(session_id, phase) ON DELETE CASCADE
        );
        CREATE TABLE agent_checkpoint.conversation_summaries (
            session_id uuid NOT NULL REFERENCES agent_checkpoint.diagnosis_sessions(id) ON DELETE CASCADE,
            version int NOT NULL CHECK(version>0), covered_phase int NOT NULL CHECK(covered_phase>0),
            fingerprint text NOT NULL, payload jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(session_id,version), UNIQUE(session_id,fingerprint)
        );
        CREATE TABLE agent_checkpoint.conversation_summary_attempts (
            session_id uuid NOT NULL REFERENCES agent_checkpoint.diagnosis_sessions(id) ON DELETE CASCADE,
            fingerprint text NOT NULL, payload jsonb NOT NULL,
            PRIMARY KEY(session_id,fingerprint)
        )
    """)


def downgrade():
    op.execute("DROP TABLE agent_checkpoint.conversation_summary_attempts, agent_checkpoint.conversation_summaries, agent_checkpoint.conversation_messages")
