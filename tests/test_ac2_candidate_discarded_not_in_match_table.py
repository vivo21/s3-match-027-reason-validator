"""AC2: 没有有效理由的候选被丢弃，不写入 match 表。

落库断言基于真实写库路径 process_match_batch（批次写库前校验）。
"""
from app.batch_pipeline import process_match_batch
from app.models import Match as MatchRow
from app.models import MatchRun
from app.validator import Evidence, Match, Reason

SNAP = {"company": {"industry": "精密加工"}}


def _run(session):
    run = MatchRun()
    session.add(run)
    session.flush()
    return run


def test_candidate_all_reasons_inconsistent_not_written(session):
    """唯一理由证据不一致 → 候选丢弃 → match 表零行。"""
    run = _run(session)
    candidate = Match(
        candidate_id="cand-dead",
        reasons=[
            Reason(
                text="行业为食品加工",
                evidences=[Evidence("company.industry", "食品加工", "2026-11-01T00:00:00Z")],
            )
        ],
    )
    results = process_match_batch(session, run, [candidate], {"cand-dead": SNAP})
    session.flush()

    assert results[0].discarded is True
    rows = session.query(MatchRow).filter_by(candidate_id="cand-dead").all()
    assert rows == []


def test_candidate_reasons_all_removed_then_discarded(session):
    """多条理由全部被删 → 候选同样丢弃。"""
    run = _run(session)
    candidate = Match(
        candidate_id="cand-dead2",
        reasons=[
            Reason("行业食品加工", [Evidence("company.industry", "食品加工", "x")]),
            Reason("没有证据", []),
        ],
    )
    results = process_match_batch(session, run, [candidate], {"cand-dead2": SNAP})
    session.flush()
    assert results[0].discarded is True
    assert session.query(MatchRow).filter_by(candidate_id="cand-dead2").count() == 0


def test_mixed_batch_only_valid_candidates_written(session):
    """同一批次：好候选入库、坏候选丢弃；入库候选的理由为校验后的有效理由。

    good 候选有一条坏理由 + 一条好理由：候选保留，坏理由被删（不入库）。
    """
    run = _run(session)
    good = Match(
        candidate_id="cand-good",
        reasons=[
            Reason("行业食品加工", [Evidence("company.industry", "食品加工", "2026-11-01T00:00:00Z")]),
            Reason("行业精密加工", [Evidence("company.industry", "精密加工", "2026-11-01T00:00:00Z")]),
        ],
    )
    dead = Match(
        candidate_id="cand-dead",
        reasons=[Reason("行业食品加工", [Evidence("company.industry", "食品加工", "x")])],
    )
    process_match_batch(
        session, run, [good, dead], {"cand-good": SNAP, "cand-dead": SNAP}
    )
    session.flush()

    assert session.query(MatchRow).filter_by(run_id=run.id).count() == 1
    row = session.query(MatchRow).filter_by(candidate_id="cand-good").one()
    # 入库的 reasons 只含通过校验的那条（人工核对的字面期望）
    assert row.reasons == [
        {
            "text": "行业精密加工",
            "evidences": [
                {
                    "field_path": "company.industry",
                    "value": "精密加工",
                    "updated_at": "2026-11-01T00:00:00Z",
                }
            ],
        }
    ]


def test_missing_snapshot_discards_candidate(session):
    """快照完全缺失（空快照）→ 所有理由删除 → 候选丢弃。"""
    run = _run(session)
    candidate = Match(
        candidate_id="cand-nosnap",
        reasons=[Reason("行业精密加工", [Evidence("company.industry", "精密加工", "x")])],
    )
    results = process_match_batch(session, run, [candidate], {})
    session.flush()
    assert results[0].discarded is True
    assert session.query(MatchRow).filter_by(candidate_id="cand-nosnap").count() == 0
