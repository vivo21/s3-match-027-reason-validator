"""match_run / match 基础表（不含丢弃日志字段）

对接说明：平台基础工单若已建这两张表，集成时删除本迁移、只保留 0002。
本迁移在独立验收环境中建立本单依赖的最小表结构。

Revision ID: 0001_match_tables
Revises:
Create Date: 2026-12-01

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

JsonDocument = sa.JSON().with_variant(JSONB(), "postgresql")

revision: str = "0001_match_tables"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "match_run",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("org_id", sa.Uuid(), nullable=True),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "match",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("match_run.id"), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=True),
        sa.Column("site_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("candidate_id", sa.String(64), nullable=False),
        sa.Column("snapshot_ref", JsonDocument, nullable=True),
        sa.Column("reasons", JsonDocument, nullable=False),
        sa.Column("score_cents", sa.Integer(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
    )
    # 索引与模型元数据严格一致（只有 run_id / candidate_id 带 index=True；
    # 主键自带索引，不再重复建）
    op.create_index("ix_match_run_id", "match", ["run_id"])
    op.create_index("ix_match_candidate_id", "match", ["candidate_id"])


def downgrade() -> None:
    op.drop_table("match")
    op.drop_table("match_run")
