"""corkfloat-12 · 测一：关系错误仍生成正式取样（应红）。

开场夹具：浮选批 FL-A 的批号挂到 B 批的冲坯托 T-B（错源绑定）。
期望：取样开立当场校验关系，关系不合法则取样主行根本不创建，
更不得进入正式表。
"""
from __future__ import annotations

import pytest

from backend.rules import RuleError
from backend.float_sample_flow import (
    formal_sample_count,
    integrity_violations,
    list_samples,
    open_sample,
    promote_sample,
    update_sample_source,
)
from backend.tray_bind_flow import (
    bind_tray,
    confirm_rebind,
    float_page,
    pending_binding,
)
from tests.f12_common import fresh_conn, misbind_first, world


@pytest.fixture
def conn(tmp_path):
    c = fresh_conn(tmp_path / "cf12_batch.db")
    yield c
    c.close()


def test_valid_relation_creates_formal_binding(conn):
    w = world(conn)
    b = bind_tray(conn, lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    assert b["state"] == "正式"
    assert b["relation_valid"] == 1


def test_misbind_then_sample_creates_no_sample_row(conn):
    """错绑仍取样：关系不合法，取样主行不得创建。"""
    w = misbind_first(conn)
    staged = pending_binding(conn, w["l1"])
    assert staged is not None
    assert staged["relation_valid"] == 0

    with pytest.raises(RuleError):
        open_sample(
            conn,
            sample_code="SP-F12-01",
            lot_id=w["l1"],
            tray_id=w["t2"],
            operator="corker",
        )
    assert (
        conn.execute("SELECT id FROM float_samples WHERE sample_code='SP-F12-01'").fetchone()
        is None
    ), "错源关系下取样主行根本不创建"
    assert formal_sample_count(conn) == 0


def test_reroute_requires_confirm_before_new_sampling(conn):
    """错绑后改正源：需确认纠绑，确认前不允许新的取样写入。"""
    w = misbind_first(conn)
    with pytest.raises(RuleError):
        open_sample(conn, sample_code="SP-EARLY", lot_id=w["l1"], tray_id=w["t1"], operator="corker")

    proposal = bind_tray(conn, lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    assert proposal["state"] == "纠绑暂存"
    with pytest.raises(RuleError):
        open_sample(conn, sample_code="SP-PENDING", lot_id=w["l1"], tray_id=w["t1"], operator="corker")

    confirmed = confirm_rebind(conn, proposal["id"], operator="corker")
    assert confirmed["state"] == "正式"
    ok = open_sample(conn, sample_code="SP-AFTER", lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    assert ok["mode"] == "暂存"


def test_wrong_source_sample_never_enters_formal_table(conn):
    """错源取样进正式表一律算失败。"""
    w = world(conn)
    bind_tray(conn, lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    s = open_sample(conn, sample_code="SP-OK", lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    with pytest.raises(RuleError):
        update_sample_source(conn, s["id"], w["t2"], operator="corker")
    # 直接篡改后升正式：仍须失败
    conn.execute("UPDATE float_samples SET tray_id=? WHERE id=?", (w["t2"], s["id"]))
    conn.commit()
    with pytest.raises(RuleError):
        promote_sample(conn, s["id"], operator="corker")
    assert formal_sample_count(conn) == 0
    assert integrity_violations(conn) == 0


def test_sample_source_locked_while_rebind_pending(conn):
    """已开取样遇到可疑绑定时源字段锁死只读。"""
    w = world(conn)
    bind_tray(conn, lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    s = open_sample(conn, sample_code="SP-LOCK", lot_id=w["l1"], tray_id=w["t1"], operator="corker")
    # 可疑绑定进入纠绑暂存：FL-A 被指到 T-B
    bind_tray(conn, lot_id=w["l1"], tray_id=w["t2"], operator="corker")
    with pytest.raises(RuleError):
        update_sample_source(conn, s["id"], w["t1"], operator="corker")
    assert list_samples(conn, w["l1"])[0]["source_locked"] == 1


def test_viewer_cannot_bind(conn):
    w = world(conn)
    with pytest.raises(PermissionError):
        bind_tray(conn, lot_id=w["l1"], tray_id=w["t1"], operator="viewer")
