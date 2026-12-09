"""Store human-approved, versioned experience apart from diagnostic and tool state."""

from alembic import op

revision = "0008_incident_memory"
down_revision = "0007_interactive_diagnosis"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE agent_checkpoint.incident_versions (
            incident_id uuid NOT NULL, version int NOT NULL CHECK (version >= 1),
            base_id integer NOT NULL REFERENCES public.knowledge_bases(id),
            session_id uuid REFERENCES agent_checkpoint.diagnosis_sessions(id),
            case_id varchar(36) REFERENCES public.diagnosis_cases(id),
            report_version int NOT NULL,
            report_sha256 text NOT NULL, request_id uuid NOT NULL, request_sha256 text NOT NULL,
            product text NOT NULL, product_version text, environment text,
            signals text[] NOT NULL, subject jsonb NOT NULL, content jsonb NOT NULL, evidence_refs jsonb NOT NULL,
            status text NOT NULL CHECK (status IN ('DRAFT','CONFIRMED','REVOKED','SUPERSEDED')),
            confirmed_by text, confirmed_at timestamptz, revocation jsonb,
            summary text, index_status text NOT NULL CHECK (index_status IN ('UNINDEXED','PENDING','READY','FAILED')),
            embedding_model text, embedding_version text, embedding public.vector(2560),
            created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            PRIMARY KEY(incident_id, version), UNIQUE(base_id, request_id),
            CHECK (session_id IS NOT NULL OR case_id IS NOT NULL),
            CHECK (status <> 'CONFIRMED' OR (confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL)),
            CHECK (index_status <> 'READY' OR (embedding IS NOT NULL AND embedding_model IS NOT NULL AND embedding_version IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX incident_current_version ON agent_checkpoint.incident_versions(incident_id)
        WHERE status IN ('DRAFT','CONFIRMED')
    """)
    op.execute("""
        CREATE INDEX incident_search_scope ON agent_checkpoint.incident_versions(base_id,product,embedding_model)
        WHERE status='CONFIRMED' AND index_status='READY'
    """)


def downgrade():
    op.execute("DROP TABLE agent_checkpoint.incident_versions")
