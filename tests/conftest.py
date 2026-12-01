import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.models import Base  # noqa: E402


@pytest.fixture()
def session():
    """内存 SQLite 会话，表结构由模型元数据建立。

    PostgreSQL 集成验证另走 tests/test_postgres_integration.py（需 PG 时）。
    核心校验逻辑与数据库无关，SQLite 足够覆盖 AC 落库断言。
    """
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
