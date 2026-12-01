"""边界用例：真实输入形状（快照嵌套/列表路径/数值类型/空值/超长文本）。

期望值为人工核对字面量。
"""
import pytest

from app.validator import (
    TEXT_MISSING_DISPLAY_VALUE,
    VALUE_MISMATCH,
    Evidence,
    Match,
    Reason,
    display_value,
    resolve_path,
    validate_reasons,
    values_equal,
)

SNAP = {
    "company": {
        "name": "蓝鲸制造",
        "revenue_cents": 5200000,
        "growth": 1.5,
        "export_ready": True,
        "note": None,
        "tags": ["长三角", "供应链"],
    },
    "empty_str": "",
}


# ---------- resolve_path ----------

def test_resolve_path_nested_and_list_index():
    assert resolve_path(SNAP, "company.name") == (True, "蓝鲸制造")
    assert resolve_path(SNAP, "company.tags.1") == (True, "供应链")
    assert resolve_path(SNAP, "company.tags.2") == (False, None)
    assert resolve_path(SNAP, "company.name.first") == (False, None)  # 标量继续下钻
    assert resolve_path(SNAP, "") == (False, None)
    assert resolve_path(SNAP, "company.note") == (True, None)  # 存在但值为 None
    assert resolve_path({}, "any.path") == (False, None)


# ---------- display_value（README 同源规则） ----------

@pytest.mark.parametrize(
    "value,shown",
    [
        ("精密加工", "精密加工"),
        (45, "45"),
        (5200000, "5200000"),  # 整数千分位禁止：金额按分存整数
        (1.5, "1.5"),
        (2.0, "2"),            # float 去尾零
        (True, "true"),
        (False, "false"),
        (None, ""),
        (0, "0"),
    ],
)
def test_display_value_rules(value, shown):
    assert display_value(value) == shown


# ---------- values_equal（类型敏感） ----------

def test_bool_never_equals_int():
    assert not values_equal(True, 1)
    assert not values_equal(1, True)
    assert not values_equal(False, 0)
    assert values_equal(True, True)


def test_int_float_cross_type_equal_by_value():
    assert values_equal(100, 100.0)
    assert values_equal(100.0, 100)


def test_none_semantics():
    assert values_equal(None, None)
    assert not values_equal(None, 0)
    assert not values_equal(None, "")


# ---------- 端到端边界 ----------

def test_bool_evidence_display_in_text():
    good = Reason(
        text="已具备出口能力（export_ready = true）",
        evidences=[Evidence("company.export_ready", True, "2026-11-01T00:00:00Z")],
    )
    result = validate_reasons(Match("c1", reasons=[good]), SNAP)
    assert result.valid_reasons == [good]


def test_bool_evidence_with_wrong_literal_in_text():
    bad = Reason(
        text="已具备出口能力（export_ready = True）",  # 大写 True 不算
        evidences=[Evidence("company.export_ready", True, "2026-11-01T00:00:00Z")],
    )
    result = validate_reasons(Match("c1", reasons=[bad]), SNAP)
    assert result.rejections[0].code == TEXT_MISSING_DISPLAY_VALUE


def test_none_value_evidence_rejected_on_display_rule():
    """快照值 None：路径存在、值相等、updated_at 非空都过，
    但展示值为空串无法满足「文本包含」→ 按规则 4 删除。"""
    bad = Reason(
        text="备注为空",
        evidences=[Evidence("company.note", None, "2026-11-01T00:00:00Z")],
    )
    result = validate_reasons(Match("c1", reasons=[bad]), SNAP)
    assert result.discarded is True
    assert result.rejections[0].code == TEXT_MISSING_DISPLAY_VALUE


def test_int_vs_string_not_equal():
    """证据把整数写成字符串 "5200000" → 与快照整数不等 → 删除。"""
    bad = Reason(
        text="营收 5200000 分",
        evidences=[Evidence("company.revenue_cents", "5200000", "2026-11-01T00:00:00Z")],
    )
    result = validate_reasons(Match("c1", reasons=[bad]), SNAP)
    assert result.rejections[0].code == VALUE_MISMATCH


def test_display_value_no_thousands_separator_required():
    """文本写成 5,200,000（带千分位）不算包含展示值 5200000 → 删除。"""
    bad = Reason(
        text="年营收 5,200,000 元",
        evidences=[Evidence("company.revenue_cents", 5200000, "2026-11-01T00:00:00Z")],
    )
    result = validate_reasons(Match("c1", reasons=[bad]), SNAP)
    assert result.rejections[0].code == TEXT_MISSING_DISPLAY_VALUE


def test_empty_reasons_list_discards_candidate():
    result = validate_reasons(Match("c1", reasons=[]), SNAP)
    assert result.discarded is True
    assert result.rejections == []


def test_long_text_and_many_evidences_all_pass():
    evidences = [
        Evidence("company.name", "蓝鲸制造", "2026-11-01T00:00:00Z"),
        Evidence("company.tags.0", "长三角", "2026-11-01T00:00:00Z"),
        Evidence("company.tags.1", "供应链", "2026-11-01T00:00:00Z"),
    ]
    text = ("蓝鲸制造位于长三角，深耕供应链" + "，服务网络覆盖全国。" * 100)
    good = Reason(text, evidences)
    result = validate_reasons(Match("c1", reasons=[good]), SNAP)
    assert result.valid_reasons == [good]


def test_order_preserved_valid_reasons_and_rejections():
    r_del1 = Reason("精密加工", [Evidence("company.name_note", "x", "x")])  # 路径不存在→删
    r_ok2 = Reason("位于长三角，行业精密加工", [Evidence("company.tags.0", "长三角", "2026-11-01T00:00:00Z")])
    r_del3 = Reason("行业珠三角", [Evidence("company.tags.0", "珠三角", "2026-11-01T00:00:00Z")])  # 与快照不符→删
    r_ok3 = Reason("长三角供应链", [
        Evidence("company.tags.0", "长三角", "2026-11-01T00:00:00Z"),
        Evidence("company.tags.1", "供应链", "2026-11-01T00:00:00Z"),
    ])
    result = validate_reasons(Match("c1", reasons=[r_del1, r_ok2, r_del3, r_ok3]), SNAP)
    assert result.valid_reasons == [r_ok2, r_ok3]  # 原顺序
    assert [(r.reason_index, r.code) for r in result.rejections] == [
        (0, "field_path_missing"),
        (2, "value_mismatch"),
    ]
