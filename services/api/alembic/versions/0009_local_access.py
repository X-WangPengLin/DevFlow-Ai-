"""Add account ownership without claiming legacy data."""
from alembic import op

revision = "0009_local_access"
down_revision = "0008_incident_memory"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE devflow_accounts (
            id uuid PRIMARY KEY, username varchar(64) NOT NULL UNIQUE, password_hash text NOT NULL,
            review_role text CHECK (review_role IN ('owner', 'second', 'adjudicator')),
            enabled boolean NOT NULL DEFAULT true
        );
        CREATE TABLE devflow_login_sessions (
            token_hash char(64) PRIMARY KEY,
            account_id uuid NOT NULL REFERENCES devflow_accounts(id) ON DELETE CASCADE,
            expires_at timestamptz NOT NULL
        );
        CREATE INDEX devflow_sessions_expiry ON devflow_login_sessions(expires_at);
        CREATE TABLE devflow_base_owners (
            base_id integer PRIMARY KEY REFERENCES knowledge_bases(id) ON DELETE CASCADE,
            account_id uuid NOT NULL REFERENCES devflow_accounts(id)
        );
        CREATE INDEX devflow_owned_bases ON devflow_base_owners(account_id);
    """)


def downgrade():
    op.execute("DROP TABLE devflow_base_owners, devflow_login_sessions, devflow_accounts")
