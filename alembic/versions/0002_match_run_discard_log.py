"""match_run 丢弃日志字段迁移（本单交付物之一）

discard_log：JSONB 数组，校验器丢弃候选时逐条追加，
记录候选与被丢弃原因（AC3 的落库形态）。

对接说明：平台已有 match_run 表时，单独执行本迁移即可接入。

Revision ID: 0002_match_run_discard_log
Revises: 0001_match_tables
Create Date: 2026-12-01

"""
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

# 与 app.models.JsonDocument 一致：PG 用 JSONB，其他方言回落 JSON
JsonDocument = sa.JSON().with_variant(JSONB(), "postgresql")

revision: str = "0002_match_run_discard_log"
down_revision: Union[str, None] = "0001_match_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # server_default 保证既有行（历史批次）得到空数组而非 NULL，
    # 校验器与读取端无需 None 分支。PG 的 JSON 列默认值需显式 cast；
    # SQLite（验收环境）不支持 :: 语法，按方言分支。
    dialect = context.get_bind().dialect.name
    default = sa.text("'[]'::json") if dialect == "postgresql" else sa.text("'[]'")
    op.add_column(
        "match_run",
        sa.Column(
            "discard_log",
            JsonDocument,
            nullable=False,
            server_default=default,
        ),
    )


def downgrade() -> None:
    op.drop_column("match_run", "discard_log")
