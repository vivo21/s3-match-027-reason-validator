"""AC1: 字段值与快照不一致的理由会被移除（并附原因）。

期望值全部为人工核对的字面量，不由实现生成。
"""
from app.validator import (
    FIELD_PATH_MISSING,
    TEXT_MISSING_DISPLAY_VALUE,
    UPDATED_AT_EMPTY,
    VALUE_MISMATCH,
    Evidence,
    Match,
    Reason,
    validate_reasons,
)

SNAPSHOT = {
    "company": {
        "name": "蓝鲸制造",
        "industry": "精密加工",
        "revenue_cents": 5200000,
        "headcount": 45,
        "export_ready": True,
        "growth": 1.5,
    },
    "tags": ["长三角", "供应链"],
}


def _m(reasons):
    return Match(candidate_id="cand-01", reasons=reasons)


def test_value_mismatch_reason_removed():
    """快照 revenue_cents=5200000，理由引用 5000000 → 不一致，理由删除。"""
    bad = Reason(
        text="年营收 5000000 分，规模匹配",
        evidences=[
            Evidence("company.revenue_cents", 5000000, "2026-11-30T08:00:00Z")
        ],
    )
    good = Reason(
        text="行业为精密加工，与需求吻合",
        evidences=[Evidence("company.industry", "精密加工", "2026-11-30T08:00:00Z")],
    )
    result = validate_reasons(_m([bad, good]), SNAPSHOT)

    assert result.valid_reasons == [good]
    assert len(result.rejections) == 1
    rej = result.rejections[0]
    assert rej.code == VALUE_MISMATCH
    assert rej.reason_index == 0
    assert rej.candidate_id == "cand-01"
    # detail 必须同时给出证据值与快照值，便于人工排查
    assert "5000000" in rej.detail and "5200000" in rej.detail


def test_field_path_missing_reason_removed():
    bad = Reason(
        text="员工数 45 人",
        evidences=[Evidence("company.staff_count", 45, "2026-1-1")],
    )
    result = validate_reasons(_m([bad]), SNAPSHOT)
    assert result.valid_reasons == []
    assert result.rejections[0].code == FIELD_PATH_MISSING


def test_updated_at_empty_reason_removed():
    bad_none = Reason(
        text="员工数 45 人",
        evidences=[Evidence("company.headcount", 45, None)],
    )
    bad_blank = Reason(
        text="员工数 45 人",
        evidences=[Evidence("company.headcount", 45, "   ")],
    )
    result = validate_reasons(_m([bad_none, bad_blank]), SNAPSHOT)
    assert result.valid_reasons == []
    assert [r.code for r in result.rejections] == [UPDATED_AT_EMPTY, UPDATED_AT_EMPTY]


def test_text_missing_display_value_reason_removed():
    """证据字段值都对，但理由文本没写出该值的展示值 → 删除。"""
    bad = Reason(
        text="员工数很多，产能充足",
        evidences=[Evidence("company.headcount", 45, "2026-11-01T00:00:00Z")],
    )
    result = validate_reasons(_m([bad]), SNAPSHOT)
    assert result.valid_reasons == []
    assert result.rejections[0].code == TEXT_MISSING_DISPLAY_VALUE
    assert "'45'" in result.rejections[0].detail


def test_any_evidence_failure_kills_reason_all_evidences_checked_first_failure_recorded():
    """一条理由挂多条证据：任一证据不满足即删该理由；记录首个失败。"""
    mixed = Reason(
        text="行业精密加工、员工 45 人",
        evidences=[
            Evidence("company.industry", "精密加工", "2026-11-01T00:00:00Z"),
            Evidence("company.headcount", 99, "2026-11-01T00:00:00Z"),  # 不一致
            Evidence("company.nonexist", 1, "2026-11-01T00:00:00Z"),    # 也不存在
        ],
    )
    result = validate_reasons(_m([mixed]), SNAPSHOT)
    assert result.valid_reasons == []
    assert len(result.rejections) == 1  # 一票否决，只记一个删除记录
    assert result.rejections[0].code == VALUE_MISMATCH  # 按证据顺序取首个失败


def test_reason_without_evidences_removed():
    bad = Reason(text="感觉比较合适", evidences=[])
    result = validate_reasons(_m([bad]), SNAPSHOT)
    assert result.valid_reasons == []
    assert result.rejections[0].code == FIELD_PATH_MISSING


def test_fully_consistent_reason_kept_and_input_untouched():
    good = Reason(
        text="行业精密加工，员工 45 人，增长 1.5 倍",
        evidences=[
            Evidence("company.industry", "精密加工", "2026-11-01T00:00:00Z"),
            Evidence("company.headcount", 45, "2026-11-01T00:00:00Z"),
            Evidence("company.growth", 1.5, "2026-11-01T00:00:00Z"),
        ],
    )
    match = _m([good])
    result = validate_reasons(match, SNAPSHOT)
    assert result.valid_reasons == [good]
    assert result.rejections == []
    assert not result.discarded
    # 纯函数：输入不被修改
    assert match.reasons == [good]
