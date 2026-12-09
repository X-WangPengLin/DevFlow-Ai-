"""Add run lifecycle and tool journal; vendor setup is an explicit second step."""

from alembic import op

revision = "0005_agent_harness"
down_revision = "0004_diagnosis_cases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA agent_checkpoint")
    op.execute("""
        CREATE TABLE agent_checkpoint.runs (
            id uuid PRIMARY KEY, thread_id uuid UNIQUE NOT NULL,
            base_id integer NOT NULL REFERENCES public.knowledge_bases(id),
            case_id varchar(36) REFERENCES public.diagnosis_cases(id),
            turn_id integer NOT NULL, input_text varchar(4000),
            seed jsonb NOT NULL, budget jsonb NOT NULL, expires_at timestamptz NOT NULL,
            revision integer NOT NULL, settings_fingerprint text NOT NULL,
            status text NOT NULL CHECK (status IN ('CREATED','RUNNING','INTERRUPTED','RECOVERABLE','COMPLETED','FAILED')),
            version integer NOT NULL DEFAULT 1, attempts integer NOT NULL DEFAULT 0, attempt_id uuid,
            pause_requested boolean NOT NULL DEFAULT false,
            checkpoint_id text, next_node text, projection jsonb NOT NULL DEFAULT '{}',
            report jsonb, events jsonb NOT NULL DEFAULT '[]',
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
    """)
    op.execute("""
        CREATE TABLE agent_checkpoint.tool_calls (
            run_id uuid NOT NULL REFERENCES agent_checkpoint.runs(id) ON DELETE CASCADE,
            call_id text NOT NULL, tool_name text NOT NULL, argument_hash text NOT NULL,
            attempts integer NOT NULL DEFAULT 1, status text NOT NULL CHECK (status IN ('STARTED','COMMITTED')),
            started_at timestamptz NOT NULL DEFAULT clock_timestamp(), completed_at timestamptz,
            last_attempt_id uuid NOT NULL, result jsonb, error_type text, reused integer NOT NULL DEFAULT 0,
            PRIMARY KEY (run_id, call_id)
        )
    """)


def downgrade() -> None:
    # A downgrade removes the experimental run history and vendor checkpoints together.
    op.execute("DROP SCHEMA agent_checkpoint CASCADE")
