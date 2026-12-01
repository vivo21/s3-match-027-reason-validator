"""输入形状契约：平台统一约定带来的 datetime / UUID / Decimal 输入。

这些形状不是假设出来的：统一约定业务表时间字段是 timestamptz、主键是 UUID，
上游把 ORM 实体摊平成实体快照时必然出现。JSONB 只认 JSON 原生类型，
若不归一化，flush 抛 TypeError 会把**整个批次**回滚（好候选一起丢）。
"""
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.batch_pipeline import process_match_batch, to_jsonable
from app.models import Match as MatchRow
from app.models import MatchRun
from app.validator import Evidence, Match, Reason, display_value, validate_reasons

NAME_SNAP = {"company": {"name": "蓝鲸制造"}}


def _run(session):
    run = MatchRun()
    session.add(run)
    session.flush()
    return run


# ---------- 时间字段 ----------

def test_updated_at_datetime_is_persisted_as_iso_string(session):
    """证据时间戳来自 timestamptz（datetime 对象）时，入库应为 ISO 字符串。"""
    dt = datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc)
    run = _run(session)
    candidate = Match(
        "cand-dt",
        reasons=[Reason("蓝鲸制造", [Evidence("company.name", "蓝鲸制造", dt)])],
    )
    process_match_batch(session, run, [candidate], {"cand-dt": NAME_SNAP})
    session.flush()

    row = session.query(MatchRow).filter_by(candidate_id="cand-dt").one()
    assert row.reasons[0]["evidences"][0]["updated_at"] == "2026-11-30T08:00:00+00:00"


def test_evidence_value_datetime_persisted(session):
    """证据值本身是时间（如成立日期）时，理由文本须含其展示值，入库转 ISO。"""
    dt = datetime(2020, 5, 1, tzinfo=timezone.utc)
    snapshot = {"company": {"founded": dt}}
    candidate = Match(
        "cand-vdt",
        reasons=[Reason(f"成立于 {dt}", [Evidence("company.founded", dt, "2026-11-01T00:00:00Z")])],
    )
    run = _run(session)
    process_match_batch(session, run, [candidate], {"cand-vdt": snapshot})
    session.flush()

    row = session.query(MatchRow).filter_by(candidate_id="cand-vdt").one()
    assert row.reasons[0]["evidences"][0]["value"] == "2020-05-01T00:00:00+00:00"


def test_snapshot_with_extra_datetime_field_persisted(session):
    """快照里未被证据引用的时间字段也要能落库（snapshot_ref 存整个快照）。"""
    snapshot = {
        "company": {
            "name": "蓝鲸制造",
            "founded": datetime(2020, 5, 1, tzinfo=timezone.utc),
            "tags": ("长三角", "供应链"),
        }
    }
    candidate = Match(
        "cand-snap",
        reasons=[Reason("蓝鲸制造", [Evidence("company.name", "蓝鲸制造", "2026-11-01T00:00:00Z")])],
    )
    run = _run(session)
    process_match_batch(session, run, [candidate], {"cand-snap": snapshot})
    session.flush()

    row = session.query(MatchRow).filter_by(candidate_id="cand-snap").one()
    assert row.snapshot_ref["company"]["founded"] == "2020-05-01T00:00:00+00:00"
    assert row.snapshot_ref["company"]["tags"] == ["长三角", "供应链"]


# ---------- 候选 ID ----------

def test_candidate_id_uuid_with_str_snapshot_key(session):
    """候选 ID 是 UUID、快照字典键是字符串时仍要命中快照，而不是整批丢弃。"""
    uid = uuid.uuid4()
    candidate = Match(
        str(uid),
        reasons=[Reason("蓝鲸制造", [Evidence("company.name", "蓝鲸制造", "2026-11-01T00:00:00Z")])],
    )
    run = _run(session)
    results = process_match_batch(session, run, [candidate], {str(uid): NAME_SNAP})
    session.flush()

    assert results[0].discarded is False
    assert session.query(MatchRow).filter_by(candidate_id=str(uid)).count() == 1


def test_candidate_id_uuid_object_is_normalized(session):
    """候选 ID 直接传 UUID 对象：快照用 UUID 键命中，入库列统一为字符串。"""
    uid = uuid.uuid4()
    candidate = Match(
        uid,
        reasons=[Reason("蓝鲸制造", [Evidence("company.name", "蓝鲸制造", "2026-11-01T00:00:00Z")])],
    )
    run = _run(session)
    process_match_batch(session, run, [candidate], {uid: NAME_SNAP})
    session.flush()

    row = session.query(MatchRow).filter_by(candidate_id=str(uid)).one()
    assert isinstance(row.candidate_id, str)


def test_discarded_uuid_candidate_log_is_json_serializable(session):
    """被丢弃的 UUID 候选写进 discard_log 时也要能序列化（否则整批回滚）。"""
    uid = uuid.uuid4()
    candidate = Match(
        uid,
        reasons=[Reason("行业食品加工", [Evidence("company.name", "食品加工", "x")])],
    )
    run = _run(session)
    process_match_batch(session, run, [candidate], {str(uid): NAME_SNAP})
    session.flush()
    session.expire_all()

    stored = session.get(MatchRun, run.id).discard_log
    assert stored[0]["candidate_id"] == str(uid)
    json.dumps(stored)


# ---------- 数值类型 ----------

def test_decimal_value_persisted_as_int(session):
    """金额以 Decimal 传入（Numeric 列读出的常见形态），整数应落成 int。"""
    amount = Decimal("5200000.00")
    snapshot = {"company": {"revenue_cents": amount}}
    candidate = Match(
        "cand-dec",
        reasons=[
            Reason(f"营收 {amount} 分", [Evidence("company.revenue_cents", amount, "x")])
        ],
    )
    run = _run(session)
    process_match_batch(session, run, [candidate], {"cand-dec": snapshot})
    session.flush()

    row = session.query(MatchRow).filter_by(candidate_id="cand-dec").one()
    assert row.reasons[0]["evidences"][0]["value"] == 5200000
    assert isinstance(row.reasons[0]["evidences"][0]["value"], int)


def test_decimal_fraction_keeps_precision(session):
    """非整数 Decimal 不能转 float：0.1 转 float 会丢精度，落库应保留十进制写法。"""
    rate = Decimal("0.1")
    snapshot = {"company": {"share": rate}}
    candidate = Match(
        "cand-ratio",
        reasons=[Reason(f"占比 {rate}", [Evidence("company.share", rate, "x")])],
    )
    run = _run(session)
    process_match_batch(session, run, [candidate], {"cand-ratio": snapshot})
    session.flush()

    row = session.query(MatchRow).filter_by(candidate_id="cand-ratio").one()
    assert row.reasons[0]["evidences"][0]["value"] == "0.1"


def test_negative_zero_display_value():
    """-0.0 的展示值必须是 "0"：理由文本不会写带负号的零。"""
    assert display_value(-0.0) == "0"
    assert display_value(0.0) == "0"


def test_to_jsonable_nested_structures():
    """归一化要递归进容器，快照里嵌套的时间/UUID 不能漏。"""
    uid = uuid.uuid4()
    converted = to_jsonable({"a": [datetime(2020, 1, 1), {"b": uid}], "c": (1, 2)})
    assert converted == {"a": ["2020-01-01T00:00:00", {"b": str(uid)}], "c": [1, 2]}


# ---------- run 的前置条件 ----------

def test_run_not_added_to_session_raises(session):
    """run 没 add 就调用：应给出指向调用契约的错误，而不是数据库约束报错。"""
    run = MatchRun()
    with pytest.raises(ValueError):
        process_match_batch(session, run, [], {})


def test_pending_run_is_flushed_before_writing(session):
    """run 已 add 但未 flush：函数自己补 flush，主键在写 match 前生成。"""
    run = MatchRun()
    session.add(run)
    assert run.id is None
    process_match_batch(session, run, [], {})
    assert run.id is not None
    assert session.get(MatchRun, run.id) is not None
