"""Add device_push_tokens table with strict tenant RLS isolation.

Revision ID: 0013_device_push_tokens
Revises: 0012_auth_credentials_rls
Create Date: 2026-12-14 18:20:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0013_device_push_tokens"
down_revision: str | None = "0012_auth_credentials_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS device_push_tokens (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            tenant_id VARCHAR(64) NOT NULL,
            user_id UUID NOT NULL,
            platform VARCHAR(16) NOT NULL,
            device_id VARCHAR(128) NOT NULL DEFAULT '',
            token_hash VARCHAR(64) NOT NULL,
            token TEXT NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT TRUE,
            last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_device_push_token UNIQUE (tenant_id, user_id, token_hash)
        );
        CREATE INDEX IF NOT EXISTS idx_device_push_tokens_lookup
            ON device_push_tokens (tenant_id, user_id, is_active);

        ALTER TABLE device_push_tokens ENABLE ROW LEVEL SECURITY;
        ALTER TABLE device_push_tokens FORCE ROW LEVEL SECURITY;

        DROP POLICY IF EXISTS device_push_tokens_tenant_isolation ON device_push_tokens;
        CREATE POLICY device_push_tokens_tenant_isolation ON device_push_tokens
            AS PERMISSIVE FOR ALL
            USING (
                CURRENT_USER = 'procure_admin'
                OR tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            )
            WITH CHECK (
                CURRENT_USER = 'procure_admin'
                OR tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            );

        DO $$
        BEGIN
            GRANT SELECT, INSERT, UPDATE, DELETE ON device_push_tokens TO procure_admin, procure_workflow;
        EXCEPTION WHEN undefined_object OR insufficient_privilege OR undefined_table THEN
            NULL;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP POLICY IF EXISTS device_push_tokens_tenant_isolation ON device_push_tokens;
        DROP TABLE IF EXISTS device_push_tokens;
        """
    )
