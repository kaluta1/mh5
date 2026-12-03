"""Advertising module finalization: guided campaign drafts (idempotent create, edit versions), objective,
automated pre-review flags and ad media upload tracking.

Revision ID: c7e9a1b3d5f8
Revises: a2c4e6f8b0d3
Create Date: 2026-12-04

Additive only. Nothing is backfilled; existing campaigns, creatives, balances and earnings are unchanged.
  * adv_campaigns: client_key (the browser's draft key: a retried "create" returns the same draft instead of
    a duplicate; unique per advertiser), edit_version (optimistic concurrency for autosave from several
    tabs or devices), objective (informational label; no billing effect).
  * adv_creatives: client_key (unique per campaign), edit_version, auto_review (automated pre-review
    findings shown to the reviewing administrator; never an approval).
  * adv_media_uploads: every advertising image/video stored, so a replaced or removed file that no creative
    references any more can be deleted safely later (orphan cleanup).
Downgrade refuses while any new data exists.
"""
import sqlalchemy as sa
from alembic import op

revision = "c7e9a1b3d5f8"
down_revision = "a2c4e6f8b0d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("adv_campaigns", sa.Column("client_key", sa.String(64), nullable=True))
    op.add_column("adv_campaigns", sa.Column("edit_version", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("adv_campaigns", sa.Column("objective", sa.String(30), nullable=True))
    op.create_index("ux_adv_campaign_client_key", "adv_campaigns", ["advertiser_user_id", "client_key"], unique=True)

    op.add_column("adv_creatives", sa.Column("client_key", sa.String(64), nullable=True))
    op.add_column("adv_creatives", sa.Column("edit_version", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("adv_creatives", sa.Column("auto_review", sa.JSON(), nullable=True))
    op.create_index("ux_adv_creative_client_key", "adv_creatives", ["campaign_id", "client_key"], unique=True)

    op.create_table(
        "adv_media_uploads",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("campaign_id", sa.Integer(), sa.ForeignKey("adv_campaigns.id"), nullable=False),
        sa.Column("creative_id", sa.Integer(), sa.ForeignKey("adv_creatives.id"), nullable=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("url", sa.String(500), nullable=False),
        sa.Column("bytes", sa.Integer(), nullable=True),
        sa.Column("released_at", sa.DateTime(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind IN ('IMAGE', 'VIDEO', 'POSTER')", name="ck_adv_media_kind"),
    )
    op.create_index("ix_adv_media_uploads_id", "adv_media_uploads", ["id"])
    op.create_index("ix_adv_media_released", "adv_media_uploads", ["released_at", "deleted_at"])
    op.create_index("ix_adv_media_url", "adv_media_uploads", ["url"])


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM adv_campaigns WHERE client_key IS NOT NULL OR edit_version <> 0
                         OR objective IS NOT NULL)
               OR EXISTS (SELECT 1 FROM adv_creatives WHERE client_key IS NOT NULL OR edit_version <> 0
                            OR auto_review IS NOT NULL)
               OR EXISTS (SELECT 1 FROM adv_media_uploads) THEN
                RAISE EXCEPTION 'Advertising finalization data exists: it cannot be dropped by downgrading c7e9a1b3d5f8';
            END IF;
        END $$;
    """)
    op.drop_index("ix_adv_media_url", table_name="adv_media_uploads")
    op.drop_index("ix_adv_media_uploads_id", table_name="adv_media_uploads")
    op.drop_index("ix_adv_media_released", table_name="adv_media_uploads")
    op.drop_table("adv_media_uploads")
    op.drop_index("ux_adv_creative_client_key", table_name="adv_creatives")
    for name in ("auto_review", "edit_version", "client_key"):
        op.drop_column("adv_creatives", name)
    op.drop_index("ux_adv_campaign_client_key", table_name="adv_campaigns")
    for name in ("objective", "edit_version", "client_key"):
        op.drop_column("adv_campaigns", name)
