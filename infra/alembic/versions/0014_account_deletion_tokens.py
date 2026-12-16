"""Add account_deletion_tokens table for public self-service deletion confirmation.

Revision ID: 0014_account_deletion_tokens
Revises: 0013_device_push_tokens
Create Date: 2026-12-15 02:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0014_account_deletion_tokens"
down_revision: str | None = "0013_device_push_tokens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS account_deletion_tokens (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            token_hash VARCHAR(128) NOT NULL UNIQUE,
            expires_at TIMESTAMPTZ NOT NULL,
            consumed_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX IF NOT EXISTS ix_account_deletion_tokens_user_id
            ON account_deletion_tokens (user_id);
        CREATE INDEX IF NOT EXISTS ix_account_deletion_tokens_token_hash
            ON account_deletion_tokens (token_hash);

        DO $$
        BEGIN
            GRANT SELECT, INSERT, UPDATE, DELETE ON account_deletion_tokens TO procure_admin, procure_workflow;
        EXCEPTION WHEN undefined_object OR insufficient_privilege OR undefined_table THEN
            NULL;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS account_deletion_tokens;
        """
    )
