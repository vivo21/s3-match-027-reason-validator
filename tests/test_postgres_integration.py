"""PostgreSQL 集成验证（平台统一约定 PG16；本机 PG17.6 portable @5433）。

只在 TEST_PG_URL 环境变量存在时执行；未配置则跳过，保证离线也能跑全量单测。
验证点：
- alembic 迁移链在真实 PG 上跑通；
- discard_log 落 JSON 列，跨连接读取仍是完整结构（持久化，非内存对象）；
- 模型与迁移列一致。
"""
import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parent.parent

DB_URL = os.environ.get("TEST_PG_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="TEST_PG_URL not set")

DBNAME = "p2046_test"


def _admin_url() -> str:
    return DB_URL.rsplit("/", 1)[0] + "/" + DBNAME


@pytest.fixture()
def pg_url():
    """临时库 + alembic upgrade head；前后各清理一次，连接全部释放。"""
    from alembic import command
    from alembic.config import Config

    def drop():
        eng = create_engine(DB_URL, isolation_level="AUTOCOMMIT")
        try:
            with eng.connect() as c:
                c.execute(text(
                    f'SELECT pg_terminate_backend(pid) FROM pg_stat_activity '
                    f"WHERE datname = '{DBNAME}' AND pid <> pg_backend_pid()"
                ))
                c.execute(text(f"DROP DATABASE IF EXISTS {DBNAME}"))
        finally:
            eng.dispose()

    drop()
    eng = create_engine(DB_URL, isolation_level="AUTOCOMMIT")
    try:
        with eng.connect() as c:
            c.execute(text(f"CREATE DATABASE {DBNAME}"))
    finally:
        eng.dispose()

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", _admin_url())
    command.upgrade(cfg, "head")
    yield _admin_url()
    drop()


def test_discard_log_persisted_across_connections(pg_url):
    from app.batch_pipeline import process_match_batch
    from app.models import MatchRun
    from app.validator import Evidence, Match, Reason

    engines = []
    engine1 = create_engine(pg_url)
    engines.append(engine1)
    with Session(engine1) as session:
        run = MatchRun()
        session.add(run)
        session.flush()
        candidate = Match(
            "cand-pg",
            reasons=[Reason(
                "营收 5000000 分",
                [Evidence("company.revenue_cents", 5000000, "2026-11-30T08:00:00Z")],
            )],
        )
        process_match_batch(
            session, run, [candidate],
            {"cand-pg": {"company": {"revenue_cents": 5200000}}},
        )
        session.commit()
        run_id = run.id

    # 全新 engine + Session（新连接）读回：确认库内持久化内容
    engine2 = create_engine(pg_url)
    engines.append(engine2)
    try:
        with Session(engine2) as session2:
            stored = session2.get(MatchRun, run_id).discard_log
            assert len(stored) == 1
            assert stored[0]["candidate_id"] == "cand-pg"
            assert stored[0]["codes"] == ["value_mismatch"]
            assert "5000000" in stored[0]["reason"]
            # 丢弃候选不污染 match 表
            from app.models import Match as MatchRow
            assert session2.query(MatchRow).filter_by(candidate_id="cand-pg").count() == 0
            # 列类型断言（模型 sa.JSON 在 PG 映射 json）
            row = session2.execute(text(
                "select data_type from information_schema.columns "
                "where table_name='match_run' and column_name='discard_log'"
            )).scalar()
            assert row in ("json", "jsonb")
    finally:
        for e in engines:
            e.dispose()


def test_migration_columns_match_models(pg_url):
    """alembic head 在 PG 建出的表列 == 模型元数据列。"""
    from sqlalchemy import inspect

    from app.models import Base

    engine = create_engine(pg_url)
    try:
        insp = inspect(engine)
        for table in ("match_run", "match"):
            cols = {c["name"] for c in insp.get_columns(table)}
            assert cols == {c.name for c in Base.metadata.tables[table].columns}, table
    finally:
        engine.dispose()
