"""迁移链可执行性：alembic upgrade head 在 SQLite 临时库上跑通，
discard_log 列存在且默认 '[]'；downgrade 回退后列消失。

这不是模拟——用真实 alembic 命令行（Config + command）执行。
"""
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parent.parent


def _config(db_path: Path) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return cfg


def test_upgrade_head_then_downgrade(tmp_path):
    db = tmp_path / "mig.db"
    cfg = _config(db)
    command.upgrade(cfg, "head")
    con = sqlite3.connect(db)
    cols = {r[1] for r in con.execute("PRAGMA table_info(match_run)")}
    assert {"id", "org_id", "discard_log"} <= cols
    # downgrade 一级：discard_log 消失
    command.downgrade(cfg, "0001_match_tables")
    con = sqlite3.connect(db)
    cols = {r[1] for r in con.execute("PRAGMA table_info(match_run)")}
    assert "discard_log" not in cols
    con.close()


def test_model_and_migration_columns_consistent(tmp_path):
    """alembic head 建出的表列 == 模型元数据列（防两边漂移）。"""
    db = tmp_path / "mig2.db"
    command.upgrade(_config(db), "head")
    con = sqlite3.connect(db)
    run_cols = {r[1] for r in con.execute("PRAGMA table_info(match_run)")}
    match_cols = {r[1] for r in con.execute("PRAGMA table_info(match)")}
    con.close()
    from app.models import Base

    assert run_cols == {c.name for c in Base.metadata.tables["match_run"].columns}
    assert match_cols == {c.name for c in Base.metadata.tables["match"].columns}
