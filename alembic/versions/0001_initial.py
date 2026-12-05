"""Initial podcast privacy schema.

Creates the partitioned listening_events parent, its default partition, the
long-lived aggregate, the two personal tables and the opt-out / audit stubs.

Revision ID: 0001
Revises:
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The parent is declared PARTITION BY RANGE so children can be attached
    # and dropped per day. The primary key includes the partition key, which
    # PostgreSQL requires on a partitioned table.
    op.execute(
        """
        CREATE TABLE listening_events (
            id UUID NOT NULL,
            org_id UUID NOT NULL,
            site_id UUID NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            created_by VARCHAR(64) NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL,
            deleted_at TIMESTAMPTZ,
            user_id UUID,
            episode_id UUID NOT NULL,
            column_id VARCHAR(64) NOT NULL,
            guest_industry VARCHAR(64),
            occurred_at TIMESTAMPTZ NOT NULL,
            duration_seconds INTEGER NOT NULL DEFAULT 0,
            completed BOOLEAN NOT NULL DEFAULT FALSE,
            PRIMARY KEY (id, occurred_at)
        ) PARTITION BY RANGE (occurred_at)
        """
    )
    op.execute(
        "CREATE INDEX ix_listening_events_user_occurred "
        "ON listening_events (user_id, occurred_at)"
    )
    op.execute(
        "CREATE INDEX ix_listening_events_episode_occurred "
        "ON listening_events (episode_id, occurred_at)"
    )
    # A default partition keeps an out-of-window timestamp from failing the
    # ingest instead of silently landing nowhere.
    op.execute(
        "CREATE TABLE listening_events_default "
        "PARTITION OF listening_events DEFAULT"
    )

    op.create_table(
        "episode_daily_stats",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("episode_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("stat_date", sa.Date, nullable=False),
        sa.Column("play_count", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column(
            "completed_count", sa.BigInteger, nullable=False, server_default="0"
        ),
        sa.Column(
            "listened_seconds", sa.BigInteger, nullable=False, server_default="0"
        ),
        sa.UniqueConstraint(
            "org_id", "episode_id", "stat_date", name="uq_daily_stats_episode_day"
        ),
    )
    op.create_index(
        "ix_daily_stats_stat_date", "episode_daily_stats", ["stat_date"]
    )

    op.create_table(
        "listening_progress",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("episode_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "position_seconds", sa.Integer, nullable=False, server_default="0"
        ),
        sa.Column(
            "completed", sa.Boolean, nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "last_listened_at", sa.DateTime(timezone=True), nullable=False
        ),
        sa.UniqueConstraint(
            "org_id", "user_id", "episode_id", name="uq_progress_user_ep"
        ),
    )
    op.create_index("ix_progress_user", "listening_progress", ["user_id"])

    op.create_table(
        "podcast_subscriptions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("column_id", sa.String(64), nullable=False),
        sa.Column(
            "subscribed_at", sa.DateTime(timezone=True), nullable=False
        ),
        sa.UniqueConstraint(
            "org_id", "user_id", "column_id", name="uq_sub_user_col"
        ),
    )
    op.create_index(
        "ix_subscriptions_user", "podcast_subscriptions", ["user_id"]
    )

    op.create_table(
        "membership_opt_out",
        sa.Column("user_id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "opted_out", sa.Boolean, nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False
        ),
    )

    op.create_table(
        "podcast_privacy_audit",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("subject_ref", sa.String(64), nullable=False),
        sa.Column(
            "detail", sa.String(512), nullable=False, server_default=""
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_table("podcast_privacy_audit")
    op.drop_table("membership_opt_out")
    op.drop_table("podcast_subscriptions")
    op.drop_table("listening_progress")
    op.drop_table("episode_daily_stats")
    op.execute("DROP TABLE IF EXISTS listening_events_default")
    op.execute("DROP TABLE IF EXISTS listening_events")
