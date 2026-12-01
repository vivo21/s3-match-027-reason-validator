"""匹配批次写库前管道：校验 → 删理由 → 丢候选 → 写 match / match_run.discard_log。

「校验在每个匹配批次写库前运行」的落点就是 process_match_batch：
上游匹配算法产出 List[Match] + 每候选的快照 dict，本函数在同一个事务里
只把「校验后仍有有效理由」的候选写进 match 表，被丢弃候选逐条追加进
match_run.discard_log。
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session, object_session

from .models import Match as MatchRow
from .models import MatchRun
from .validator import Match, ValidatedMatch, validate_reasons

# JSON 列能直接容纳的标量。bool 是 int 子类，但原样返回即可，无需特殊分支。
_JSON_SCALARS = (str, int, float, bool)


def to_jsonable(value):
    """把任意值转成 JSON 列可序列化的形态。

    为什么需要这一步：平台统一约定业务表的时间字段是 timestamptz、主键是
    UUID，上游把 ORM 实体摊平成快照时这两类值必然出现。JSONB 写入只认
    JSON 原生类型，datetime / UUID / Decimal 会在 flush 时抛 TypeError，
    而 flush 失败回滚的是**整个批次**——单条理由的证据类型问题会放大成
    「这一批候选全部没入库，且丢弃日志也没落下」。

    转换原则：能保语义就保语义（时间转 ISO 字符串、UUID 转标准写法、
    整数值的 Decimal 转 int），实在不认识才转 str 兜底。
    """
    if value is None or isinstance(value, _JSON_SCALARS):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        # 金额按「分」存整数，Decimal("5200000.00") 落库应是 5200000 而非 5200000.0；
        # 非整数保留十进制字符串——转 float 会丢精度（0.1 会变成 0.1000000000000000055…）
        return int(value) if value == value.to_integral_value() else str(value)
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(v) for v in value]
    return str(value)


def _lookup_snapshot(snapshots: dict, candidate_id) -> dict:
    """按候选 ID 取快照，容忍 str/UUID 混用（平台统一约定主键是 UUID）。"""
    snapshot = snapshots.get(candidate_id)
    if snapshot is None:
        snapshot = snapshots.get(str(candidate_id), {})
    return snapshot


def discard_log_entry(validated: ValidatedMatch, discarded_at: datetime | None = None) -> dict:
    """match_run.discard_log 的单条记录：候选 + 原因（AC3）。

    reason 字段给人类可读汇总（首个失败原因），codes/rejections 给机器排查。
    """
    when = discarded_at or datetime.now(timezone.utc)
    first = validated.rejections[0] if validated.rejections else None
    return to_jsonable(
        {
            "candidate_id": validated.match.candidate_id,
            "reason": first.detail if first else "no valid reasons",
            "codes": sorted({r.code for r in validated.rejections}),
            "rejections": [r.as_dict() for r in validated.rejections],
            "discarded_at": when.isoformat(),
        }
    )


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
    run: 本批次的 match_run 行。未 flush 的新行会被就地 flush（生成 UUID 主键），
        但必须已经 session.add 到同一个 session，否则无法确定 run.id。
    candidates: 匹配算法产出的候选（内存 Match）。
    snapshots: candidate_id → 该候选对应实体快照 dict；键用 str 或 UUID 都能命中。

    返回每个候选的校验结果（含被丢弃者），调用方可用于统计/告警。
    """
    if object_session(run) is not session:
        raise ValueError("run must be added to the given session before processing a batch")
    if run.id is None:
        # pending 状态的 run 还没生成 UUID 主键；match.run_id 是 NOT NULL，
        # 不先 flush 的话这里会直接撞数据库约束，报错信息离调用方很远。
        session.flush()

    results: list[ValidatedMatch] = []
    new_log = list(run.discard_log or [])
    for candidate in candidates:
        candidate_id = str(candidate.candidate_id)
        snapshot = _lookup_snapshot(snapshots, candidate.candidate_id)
        validated = validate_reasons(candidate, snapshot)
        results.append(validated)
        if validated.discarded:
            new_log.append(discard_log_entry(validated))
            continue
        # 通过的候选：reasons 替换为校验后的有效理由再写库
        run_row = MatchRow(
            run_id=run.id,
            org_id=to_jsonable(candidate.org_id),
            site_id=to_jsonable(candidate.site_id),
            candidate_id=candidate_id,
            snapshot_ref=to_jsonable(snapshot),
            reasons=to_jsonable(
                [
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
                ]
            ),
        )
        session.add(run_row)
    # JSONB 列需整体赋值才触发变更跟踪（就地 append 不会被 UPDATE）
    run.discard_log = to_jsonable(new_log)
    session.flush()
    return results
