"""AC3: 丢弃日志记录候选与原因（落 match_run.discard_log）。"""
import json

from app.batch_pipeline import process_match_batch
from app.models import Match as MatchRow
from app.models import MatchRun
from app.validator import Evidence, Match, Reason

SNAP = {"company": {"industry": "精密加工", "revenue_cents": 5200000}}


def _run(session):
    run = MatchRun()
    session.add(run)
    session.flush()
    return run


def test_discard_log_contains_candidate_and_reason(session):
    run = _run(session)
    candidate = Match(
        candidate_id="cand-x",
        reasons=[
            Reason(
                text="年营收 5000000 分",
                evidences=[Evidence("company.revenue_cents", 5000000, "2026-11-30T08:00:00Z")],
            )
        ],
    )
    process_match_batch(session, run, [candidate], {"cand-x": SNAP})
    session.flush()

    # expire_all 强制放弃身份映射、真正 SELECT 读回库内持久化形态；
    # 若实现用就地 append（JSON 列不跟踪就地变更），这里会读到空日志。
    session.expire_all()
    stored = session.get(MatchRun, run.id).discard_log
    assert len(stored) == 1
    entry = stored[0]
    assert entry["candidate_id"] == "cand-x"
    # 原因可解释：code + detail，detail 含证据值与快照值
    assert entry["codes"] == ["value_mismatch"]
    assert "5000000" in entry["reason"]
    assert entry["rejections"][0]["reason_text"] == "年营收 5000000 分"
    assert entry["rejections"][0]["reason_index"] == 0
    # 整个日志必须可 JSON 序列化（JSONB 列的前提）
    json.dumps(stored)


def test_discard_log_empty_when_nothing_discarded(session):
    run = _run(session)
    candidate = Match(
        candidate_id="cand-ok",
        reasons=[Reason("行业精密加工", [Evidence("company.industry", "精密加工", "2026-11-01T00:00:00Z")])],
    )
    process_match_batch(session, run, [candidate], {"cand-ok": SNAP})
    session.flush()
    session.expire_all()
    assert session.get(MatchRun, run.id).discard_log == []


def test_multiple_discards_appended_in_order(session):
    """多候选丢弃 → 日志按批次顺序逐条追加，互不覆盖。"""
    run = _run(session)
    c1 = Match("cand-1", reasons=[Reason("a", [Evidence("company.industry", "错1", "x")])])
    c2 = Match("cand-2", reasons=[Reason("b", [Evidence("company.gone", 1, "x")])])
    process_match_batch(session, run, [c1, c2], {"cand-1": SNAP, "cand-2": SNAP})
    session.flush()
    session.expire_all()
    stored = session.get(MatchRun, run.id).discard_log
    assert [e["candidate_id"] for e in stored] == ["cand-1", "cand-2"]
    assert stored[0]["codes"] == ["value_mismatch"]
    assert stored[1]["codes"] == ["field_path_missing"]


def test_discarded_candidate_not_in_review_queue_source(session):
    """「不进入复核队列」的机制断言：复核队列以 match 表为数据源，
    丢弃候选既不在 match 表，也不会被队列查询命中。"""
    run = _run(session)
    dead = Match("cand-dead", reasons=[Reason("x", [Evidence("company.industry", "错", "x")])])
    process_match_batch(session, run, [dead], {"cand-dead": SNAP})
    session.flush()
    # 队列查询形态：本 run 的全部 match 行
    queue_rows = session.query(MatchRow).filter_by(run_id=run.id).all()
    assert "cand-dead" not in [r.candidate_id for r in queue_rows]
