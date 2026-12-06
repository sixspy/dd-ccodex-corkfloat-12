"""corkfloat-12 · 测二：浮选页把错托显示成同源（应红）。

三类假象分别见红：
1. 同源假象 —— 浮选页对错绑的批号/托对仍显示 same_source=True。
2. 可取假象 —— 错源取样被标为可升正式（pickable）。
3. 结论可发假象 —— 存在待纠绑或错源正式取样时仍判定结论可发布。
"""
from __future__ import annotations

import pytest

from backend.rules import RuleError
from backend.float_sample_flow import (
    conclusion_publishable,
    integrity_violations,
    issue_conclusion,
    list_samples,
    open_sample,
    promote_sample,
    update_sample_source,
)
from backend.tray_bind_flow import (
    bind_tray,
    confirm_rebind,
    float_page,
    propose_rebind,
)
from tests.f12_common import fresh_conn, misbind_first, world


@pytest.fixture
def conn(tmp_path):
    c = fresh_conn(tmp_path / "cf12_mirage.db")
    yield c
    c.close()


def test_float_page_does_not_show_wrong_tray_as_same_source(conn):
    """错绑（FL-A→T-B）后再纠绑到正确托，浮选页同源判定不得假阳。"""
    w = misbind_first(conn)
    page = {p["lot_id"]: p for p in float_page(conn)}
    row = page[w["l1"]]
    # 错绑未被确认为正式时，要么未绑、要么暂存；绝不被标成「已绑托 / 同源」
    assert row["bound"] is False
    assert row["same_source"] is None
    if row["pending_tray_id"] is not None:
        assert row["pending_same_source"] is False
    # 反向：正式绑到正确托后，也必须如实显示同源
    fixed = bind_tray(conn, lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    assert fixed["state"] == "纠绑暂存"
    confirm_rebind(conn, fixed["id"], operator="corker")
    page = {p["lot_id"]: p for p in float_page(conn)}
    assert page[w["l1"]]["bound"] is True
    assert page[w["l1"]]["same_source"] is True
    assert page[w["l1"]]["formal_tray_id"] == w["t1"]


def test_wrong_source_sample_not_pickable(conn):
    """可取假象：篡改成错源的后，列表 pickable 必须为 0。"""
    w = world(conn)
    bind_tray(conn, lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    s = open_sample(conn, sample_code="SP-MIRAGE", lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    promote_sample(conn, s["id"], operator="corker")
    # 事后把源字段篡成别人的托，模拟历史脏数据
    conn.execute("UPDATE float_samples SET tray_blank_id=? WHERE id=?", (w["b2"], s["id"]))
    conn.commit()
    rows = list_samples(conn, w["l1"])
    assert rows[0]["pickable"] == 0
    assert integrity_violations(conn) >= 1


def test_conclusion_blocked_by_pending_rebind(conn):
    """结论可发假象：待确认纠绑时结论不可发布。"""
    w = misbind_first(conn)
    gate = conclusion_publishable(conn, w["l1"])
    assert gate["publishable"] is False
    assert any("纠绑" in r for r in gate["reasons"])
    with pytest.raises(RuleError):
        issue_conclusion(conn, lot_id=w["l1"], text="本批可发布", operator="corker")


def test_conclusion_blocked_by_wrong_source_formal(conn):
    """存在错源正式取样时，任何批的结论都不可发布。"""
    w = world(conn)
    # 偷渡一条错源正式取样：直接写正式表
    conn.execute(
        """
        INSERT INTO float_samples(sample_code, lot_id, tray_id, lot_blank_id, tray_blank_id,
          mode, source_locked, measured_rd, note, created_at, operator)
        VALUES('SP-BAD', ?, ?, ?, ?, '正式', 0, 0, '', '2024-12-01T00:00:00Z', 'corker')
        """,
        (w["l1"], w["t2"], w["b1"], w["b2"]),
    )
    conn.commit()
    gate = conclusion_publishable(conn, w["l1"])
    assert gate["publishable"] is False
    assert any("错源" in r for r in gate["reasons"])


def test_valid_path_publishes(conn):
    """正路径：同源绑托 + 正式取样 → 结论可发布。"""
    w = world(conn)
    bind_tray(conn, lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    s = open_sample(conn, sample_code="SP-OK", lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    promote_sample(conn, s["id"], operator="corker")
    gate = conclusion_publishable(conn, w["l1"])
    assert gate["publishable"] is True
    out = issue_conclusion(conn, lot_id=w["l1"], text="同源可发布", operator="corker")
    assert out["lot_id"] == w["l1"]
