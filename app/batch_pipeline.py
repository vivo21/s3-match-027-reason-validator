"""匹配批次写库前管道：校验 → 删理由 → 丢候选 → 写 match / match_run.discard_log。

「校验在每个匹配批次写库前运行」的落点就是 process_match_batch：
上游匹配算法产出 List[Match] + 每候选的快照 dict，本函数在同一个事务里
只把「校验后仍有有效理由」的候选写进 match 表，被丢弃候选逐条追加进
match_run.discard_log。
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from .models import Match as MatchRow
from .models import MatchRun
from .validator import Match, ValidatedMatch, validate_reasons


def discard_log_entry(validated: ValidatedMatch, discarded_at: datetime | None = None) -> dict:
    """match_run.discard_log 的单条记录：候选 + 原因（AC3）。

    reason 字段给人类可读汇总（首个失败原因），codes/rejections 给机器排查。
    """
    when = discarded_at or datetime.now(timezone.utc)
    first = validated.rejections[0] if validated.rejections else None
    return {
        "candidate_id": validated.match.candidate_id,
        "reason": first.detail if first else "no valid reasons",
        "codes": sorted({r.code for r in validated.rejections}),
        "rejections": [r.as_dict() for r in validated.rejections],
        "discarded_at": when.isoformat(),
    }


def process_match_batch(
    session: Session,
    run: MatchRun,
    candidates: list[Match],
    snapshots: dict[str, dict],
) -> list[ValidatedMatch]:
    """写库前校验一个批次并落库。

    参数
    ----
    session: 事务由调用方管（本函数只 flush，不 commit），便于嵌入更大事务。
    run: 本批次的 match_run 行（必须已存在）。
    candidates: 匹配算法产出的候选（内存 Match）。
    snapshots: candidate_id → 该候选对应实体快照 dict。

    返回每个候选的校验结果（含被丢弃者），调用方可用于统计/告警。
    """
    results: list[ValidatedMatch] = []
    new_log = list(run.discard_log or [])
    for candidate in candidates:
        snapshot = snapshots.get(candidate.candidate_id, {})
        validated = validate_reasons(candidate, snapshot)
        results.append(validated)
        if validated.discarded:
            new_log.append(discard_log_entry(validated))
            continue
        # 通过的候选：reasons 替换为校验后的有效理由再写库
        run_row = MatchRow(
            run_id=run.id,
            org_id=candidate.org_id,
            site_id=candidate.site_id,
            candidate_id=candidate.candidate_id,
            snapshot_ref=snapshots.get(candidate.candidate_id),
            reasons=[
                {
                    "text": r.text,
                    "evidences": [
                        {
                            "field_path": e.field_path,
                            "value": e.value,
                            "updated_at": e.updated_at,
                        }
                        for e in r.evidences
                    ],
                }
                for r in validated.valid_reasons
            ],
        )
        session.add(run_row)
    # JSONB 列需整体赋值才触发变更跟踪（就地 append 不会被 UPDATE）
    run.discard_log = new_log
    session.flush()
    return results
