"""保存实时语音定稿与不可重放收费调用的尝试标识。"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0016_interview_voice_attempt"
down_revision = "0015_interview_execution"
branch_labels = None
depends_on = None

timestamp = sa.DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


def upgrade() -> None:
    op.create_table(
        "interview_voice_attempt",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("turn_id", sa.String(36), nullable=False),
        sa.Column("owner_token", sa.String(36), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("segments_json", sa.JSON(), nullable=False),
        sa.Column("error_code", sa.String(64)),
        sa.Column("created_at", timestamp, nullable=False),
        sa.Column("updated_at", timestamp, nullable=False),
        sa.Column("expires_at", timestamp, nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["interview_session.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "status IN ('capturing', 'finalizing', 'ready', 'interrupted', 'cancelled', 'expired')",
            name="ck_interview_voice_attempt_status",
        ),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index(
        "ix_interview_voice_attempt_turn", "interview_voice_attempt",
        ["session_id", "turn_id", "created_at"],
    )
    op.create_index("ix_interview_voice_attempt_expires", "interview_voice_attempt", ["expires_at"])


def downgrade() -> None:
    op.drop_table("interview_voice_attempt")
