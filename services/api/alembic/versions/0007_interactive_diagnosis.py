"""Add session and human input records without changing diagnostic runs."""

from alembic import op

revision = "0007_interactive_diagnosis"
down_revision = "0006_agent_reliability"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE agent_checkpoint.diagnosis_sessions (
            id uuid PRIMARY KEY, thread_id uuid UNIQUE NOT NULL,
            base_id integer NOT NULL REFERENCES public.knowledge_bases(id),
            case_id varchar(36) REFERENCES public.diagnosis_cases(id),
            seed jsonb NOT NULL, first_turn int NOT NULL, policy jsonb NOT NULL,
            max_phases int NOT NULL CHECK (max_phases > 0), expires_at timestamptz NOT NULL,
            status text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            closed_reason text
        )
    """)
    op.execute("""
        CREATE TABLE agent_checkpoint.human_turns (
            session_id uuid NOT NULL REFERENCES agent_checkpoint.diagnosis_sessions(id),
            phase int NOT NULL CHECK (phase > 0),
            check_id uuid, request_id uuid, fingerprint text NOT NULL,
            input_kind text NOT NULL, input_text varchar(4000), target jsonb,
            status text NOT NULL DEFAULT 'ACCEPTED', accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            run_id uuid UNIQUE REFERENCES agent_checkpoint.runs(id), decision jsonb,
            PRIMARY KEY (session_id, phase), UNIQUE (session_id, check_id), UNIQUE (session_id, request_id)
        )
    """)


def downgrade():
    op.execute("DROP TABLE agent_checkpoint.human_turns")
    op.execute("DROP TABLE agent_checkpoint.diagnosis_sessions")
