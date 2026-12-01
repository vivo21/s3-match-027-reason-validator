"""匹配模块数据模型（本单相关子集）。

统一约定落地：业务表含 id(UUID)、org_id、site_id、created_at、created_by、
updated_at、deleted_at（软删除）。金额字段一律整数「分」。

对接点（README 同步说明）：
- org_id / site_id / created_by 的类型由平台基础工单统一约定；本单以
  UUID 字符串建模，集成时如平台使用 BIGINT 只需改列类型，不改业务代码。
- 复核队列（人工复核）由兄弟工单实现，本单只保证「丢弃的候选不出现在
  match 表」——复核队列从 match 表读取，因此不写入即不进队列。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# JSON 列在 PostgreSQL 上用 JSONB（可索引、二进制存储）；
# SQLite（单测）回落普通 JSON。
JsonDocument = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    pass


class MatchRun(Base):
    """一次匹配批次。discard_log 是本单新增的丢弃日志字段。"""

    __tablename__ = "match_run"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    created_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # 丢弃日志：JSONB 数组，每条形如
    # {"candidate_id": ..., "reason": "<人可读原因>", "codes": [...],
    #  "rejections": [ReasonRejection.as_dict()...], "discarded_at": iso8601}
    discard_log: Mapped[list] = mapped_column(JsonDocument, nullable=False, default=list)

    matches: Mapped[list["Match"]] = relationship(back_populates="run")


class Match(Base):
    """通过校验、写入库中的候选推荐（进入复核队列的数据源）。"""

    __tablename__ = "match"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("match_run.id"), index=True)
    org_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    site_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    created_by: Mapped[str | None] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    candidate_id: Mapped[str] = mapped_column(String(64), index=True)
    # 快照引用与校验后的有效理由（JSONB）
    snapshot_ref: Mapped[dict | None] = mapped_column(JsonDocument)
    reasons: Mapped[list] = mapped_column(JsonDocument, nullable=False, default=list)
    # 金额按分存整数的示例字段（匹配评分无关金额时可为空）
    score_cents: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(Text)

    run: Mapped[MatchRun] = relationship(back_populates="matches")
