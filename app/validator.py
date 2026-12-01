"""推荐理由与证据字段一致性校验器（S3-MATCH-027）。

规范来源（本单范围原文）：
  实现 validate_reasons(match, snapshot)：每条理由的每个 evidence 必须满足
  1. field_path 在快照中存在；
  2. value 与快照值相等；
  3. updated_at 非空；
  4. 理由文本中包含该 value 的展示值；
  任一条件不满足则删除该条理由并记录原因；
  一个候选删完后没有任何有效理由时，整条推荐丢弃，不进入复核队列，
  并写入 match_run 的丢弃日志。校验在每个匹配批次写库前运行。

设计要点：
- 校验纯函数化：validate_reasons 不改传入对象，返回校验结果对象，
  便于在写库前事务里复用与单测。
- 每个失败附机器可读 code + 人类可读 detail，discard_log 直接消费。
- 展示值（display value）规则集中在 display_value()，README 与测试同源。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# 数据形状（与 SQLAlchemy 模型解耦的轻量结构；模型对象鸭子类型兼容）
# ---------------------------------------------------------------------------


@dataclass
class Evidence:
    """理由引用的一条证据：指向快照中的某个字段及其取值。"""

    field_path: str
    value: Any
    updated_at: str | None = None


@dataclass
class Reason:
    """一条推荐理由，携带若干证据。"""

    text: str
    evidences: list[Evidence] = field(default_factory=list)


@dataclass
class Match:
    """一条候选推荐（写库前的内存形态）。"""

    candidate_id: str
    run_id: str | None = None
    org_id: str | None = None
    site_id: str | None = None
    reasons: list[Reason] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 失败码：字符串常量而非 enum，保证 JSONB 丢弃日志直接可序列化
# ---------------------------------------------------------------------------

FIELD_PATH_MISSING = "field_path_missing"
VALUE_MISMATCH = "value_mismatch"
UPDATED_AT_EMPTY = "updated_at_empty"
TEXT_MISSING_DISPLAY_VALUE = "text_missing_display_value"


@dataclass
class ReasonRejection:
    """被删除理由的记录（候选级与批次级日志共用）。"""

    candidate_id: str
    reason_index: int
    reason_text: str
    code: str
    detail: str

    def as_dict(self) -> dict:
        return {
            "candidate_id": self.candidate_id,
            "reason_index": self.reason_index,
            "reason_text": self.reason_text,
            "code": self.code,
            "detail": self.detail,
        }


@dataclass
class ValidatedMatch:
    """单个候选的校验结果。"""

    match: Match
    valid_reasons: list[Reason]
    rejections: list[ReasonRejection]

    @property
    def discarded(self) -> bool:
        """无任何有效理由 → 整条推荐丢弃，不得进入复核队列/match 表。"""
        return len(self.valid_reasons) == 0


# ---------------------------------------------------------------------------
# 快照路径解析与展示值
# ---------------------------------------------------------------------------


def resolve_path(snapshot: dict, field_path: str) -> tuple[bool, Any]:
    """按点分路径在快照中取值，返回 (存在?, 值)。

    支持 dict 键与 list 下标（如 "company.revenue_cents"、"tags.0"）。
    路径为空串视为不存在；中途类型不支持下标访问也视为不存在（而非抛错），
    因为「路径解析失败」与「字段不存在」在业务上等价：证据无法核对。
    """
    if not field_path:
        return False, None
    current: Any = snapshot
    for part in field_path.split("."):
        if isinstance(current, dict):
            if part not in current:
                return False, None
            current = current[part]
        elif isinstance(current, (list, tuple)):
            if part.isdigit() and int(part) < len(current):
                current = current[int(part)]
            else:
                return False, None
        else:
            return False, None
    return True, current


def display_value(value: Any) -> str:
    """value 的展示值：理由文本里必须出现的字面串。

    规则（README 同源）：
    - str：原样；
    - bool：true/false（小写，区别于 int，避免 True 被当 1 核对）；
    - int：不带千分位的十进制（金额按「分」存整数，展示为分数值本身；
      若上游需要「元」展示，应由上游在 evidence.value 里给出元值）；
    - float：去掉尾零的十进制（1.50 → 1.5）；
    - None：空串——空串无法作为「包含」判定依据，调用方按规则 4 判失败。

    -0.0 单列出来归零：`f"{-0.0:.10f}"` 会得到带负号的 "-0"，而业务上
    零就是零，理由文本只会写 "0"；不归零会让零值证据全部被误删。
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if value == 0:
            return "0"
        text = f"{value:.10f}".rstrip("0").rstrip(".")
        return text if text else "0"
    return str(value)


def values_equal(snapshot_value: Any, evidence_value: Any) -> bool:
    """规则 2 的「相等」：类型敏感的严格相等。

    bool 与 int 不互相相等（True != 1）：快照布尔字段与数字证据混同是
    典型的数据事故，必须判不等。int/float 间允许数值相等（100 == 100.0），
    因为 JSONB 快照里数字类型不稳定，业务值相同即可。
    """
    if isinstance(snapshot_value, bool) or isinstance(evidence_value, bool):
        return (
            isinstance(snapshot_value, bool)
            and isinstance(evidence_value, bool)
            and snapshot_value == evidence_value
        )
    if snapshot_value is None or evidence_value is None:
        return snapshot_value is evidence_value
    return snapshot_value == evidence_value


# ---------------------------------------------------------------------------
# 核心校验
# ---------------------------------------------------------------------------


def check_evidence(reason_text: str, evidence: Evidence, snapshot: dict) -> ReasonRejection | None:
    """按规则 1→4 顺序核对单条证据；全部通过返回 None，否则首个失败的记录。

    短路取首个失败：丢弃日志需要可解释的单一原因，多因并列反而干扰排查。
    """
    exists, snapshot_value = resolve_path(snapshot, evidence.field_path)
    if not exists:
        return ReasonRejection(
            candidate_id="",
            reason_index=0,
            reason_text=reason_text,
            code=FIELD_PATH_MISSING,
            detail=f"field_path '{evidence.field_path}' not found in snapshot",
        )
    if not values_equal(snapshot_value, evidence.value):
        return ReasonRejection(
            candidate_id="",
            reason_index=0,
            reason_text=reason_text,
            code=VALUE_MISMATCH,
            detail=(
                f"field_path '{evidence.field_path}': evidence value {evidence.value!r} "
                f"!= snapshot value {snapshot_value!r}"
            ),
        )
    if evidence.updated_at is None or (
        isinstance(evidence.updated_at, str) and not evidence.updated_at.strip()
    ):
        return ReasonRejection(
            candidate_id="",
            reason_index=0,
            reason_text=reason_text,
            code=UPDATED_AT_EMPTY,
            detail=f"evidence for '{evidence.field_path}' has empty updated_at",
        )
    shown = display_value(evidence.value)
    if not shown or shown not in reason_text:
        return ReasonRejection(
            candidate_id="",
            reason_index=0,
            reason_text=reason_text,
            code=TEXT_MISSING_DISPLAY_VALUE,
            detail=(
                f"reason text does not contain display value {shown!r} "
                f"of evidence value {evidence.value!r}"
            ),
        )
    return None


def validate_reasons(match: Match, snapshot: dict) -> ValidatedMatch:
    """校验单个候选的全部理由。

    返回 ValidatedMatch：
    - valid_reasons：通过全部四条规则的理由（保持原顺序），写库时用它替换 match.reasons；
    - rejections：被删除理由及原因（reason_index 为在原列表中的下标）；
    - discarded：有效理由为空 → 调用方必须丢弃该候选并写 match_run 丢弃日志。

    输入对象不被修改；写库前的批量处理见 batch_pipeline.process_match_batch。
    """
    valid: list[Reason] = []
    rejected: list[ReasonRejection] = []
    for idx, reason in enumerate(match.reasons):
        rejection: ReasonRejection | None = None
        if not reason.evidences:
            # 无任何证据的理由无法核对，按「证据缺失」处理
            rejection = ReasonRejection(
                candidate_id=match.candidate_id,
                reason_index=idx,
                reason_text=reason.text,
                code=FIELD_PATH_MISSING,
                detail="reason has no evidences to verify against snapshot",
            )
        else:
            for evidence in reason.evidences:
                rejection = check_evidence(reason.text, evidence, snapshot)
                if rejection is not None:
                    break
        if rejection is None:
            valid.append(reason)
        else:
            rejection.candidate_id = match.candidate_id
            rejection.reason_index = idx
            rejected.append(rejection)
    return ValidatedMatch(match=match, valid_reasons=valid, rejections=rejected)
