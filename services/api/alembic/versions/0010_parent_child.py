"""Add opt-in parent/child profiles alongside the flat index."""
from alembic import op

revision = "0010_parent_child"
down_revision = "0009_local_access"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE pc_profiles (
            id text PRIMARY KEY, base_id integer NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
            name text NOT NULL, config jsonb NOT NULL, config_hash text NOT NULL, corpus_hash text NOT NULL,
            model text NOT NULL, model_hash text NOT NULL, status text NOT NULL CHECK (status IN ('building','ready','failed')),
            built_at timestamptz, stats jsonb, error text
        );
        CREATE INDEX pc_profiles_base ON pc_profiles(base_id,status);
        CREATE TABLE pc_sources (
            id text PRIMARY KEY, profile_id text NOT NULL REFERENCES pc_profiles(id) ON DELETE CASCADE,
            document_id varchar(36) NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            source_hash text NOT NULL, product text, document_version text,
            UNIQUE (profile_id,document_id)
        );
        CREATE TABLE pc_parents (
            id text PRIMARY KEY, source_id text NOT NULL REFERENCES pc_sources(id) ON DELETE CASCADE,
            page integer NOT NULL CHECK (page>=0), start_offset integer NOT NULL CHECK (start_offset>=0),
            end_offset integer NOT NULL CHECK (end_offset>start_offset), section_path jsonb NOT NULL,
            content text NOT NULL, content_hash text NOT NULL,
            UNIQUE(id,source_id,page,start_offset,end_offset), CHECK (length(content)=end_offset-start_offset)
        );
        CREATE TABLE pc_children (
            id text PRIMARY KEY, source_id text NOT NULL, parent_id text NOT NULL, page integer NOT NULL,
            parent_start integer NOT NULL, parent_end integer NOT NULL, start_offset integer NOT NULL,
            end_offset integer NOT NULL, content text NOT NULL, content_hash text NOT NULL,
            block_kind text NOT NULL, split boolean NOT NULL, embedding vector(2560) NOT NULL,
            FOREIGN KEY (parent_id,source_id,page,parent_start,parent_end)
              REFERENCES pc_parents(id,source_id,page,start_offset,end_offset) ON DELETE CASCADE,
            CHECK (start_offset>=parent_start AND end_offset<=parent_end AND end_offset>start_offset),
            CHECK (length(content)=end_offset-start_offset)
        );
        CREATE INDEX pc_children_source ON pc_children(source_id);
    """)


def downgrade():
    op.execute("DROP TABLE pc_children, pc_parents, pc_sources, pc_profiles")
