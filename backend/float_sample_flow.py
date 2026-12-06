"""浮选取样：取样开立、源锁定、改源与结论发布门禁。

防错源靠绑定怎么落库，不是靠提示条：
- 取样开立与批号托号关系在同一次校验提交里判定，关系不合法则主行根本不创建。
- 可疑绑定先记入纠绑暂存托，取样源字段在纠绑确认前锁死只读。
- 错源取样进正式表一律算失败（integrity_violations 计红）。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from backend.policy import audit, require_operator
from backend.rules import RuleError
from backend.tray_bind_flow import active_binding, pending_binding, relation_valid


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _lot(conn: sqlite3.Connection, lot_id: int) -> sqlite3.Row:
    lot = conn.execute("SELECT * FROM float_lots WHERE id=?", (lot_id,)).fetchone()
    if not lot:
        raise RuleError("浮选批号不存在")
    return lot


def _tray(conn: sqlite3.Connection, tray_id: int) -> sqlite3.Row:
    tray = conn.execute("SELECT * FROM cork_trays WHERE id=?", (tray_id,)).fetchone()
    if not tray:
        raise RuleError("冲坯托不存在")
    return tray


def _relation(conn: sqlite3.Connection, lot_id: int, tray_id: int) -> tuple[int, int, bool]:
    lot = _lot(conn, lot_id)
    tray = _tray(conn, tray_id)
    lb, tb = int(lot["blank_id"]), int(tray["blank_id"])
    return lb, tb, lb == tb


def open_sample(
    conn: sqlite3.Connection,
    *,
    sample_code: str,
    lot_id: int,
    tray_id: int,
    operator: str,
    measured_rd: float = 0.0,
    note: str = "",
) -> dict[str, Any]:
    """开取样。关系不合法或存在待确认纠绑 → 拒绝，主行不创建。"""
    require_operator(conn, operator)
    lb, tb, same = _relation(conn, lot_id, tray_id)

    pending = pending_binding(conn, lot_id)
    if pending is not None:
        raise RuleError("存在待确认纠绑，取样源锁死，禁止新的取样写入")
    if not same:
        raise RuleError("浮选批号与冲坯托不同源，禁止取样开立")

    formal = active_binding(conn, lot_id)
    if formal is None:
        raise RuleError("浮选批号尚未正式绑托，禁止取样开立")
    if int(formal["tray_id"]) != int(tray_id):
        raise RuleError("取样托与正式绑定托不一致")

    if conn.execute("SELECT id FROM float_samples WHERE sample_code=?", (sample_code,)).fetchone():
        raise RuleError("取样单号重复")

    conn.execute(
        """
        INSERT INTO float_samples(sample_code, lot_id, tray_id, lot_blank_id, tray_blank_id,
          mode, source_locked, measured_rd, note, created_at, operator)
        VALUES(?,?,?,?,?, '暂存', 0, ?, ?, ?, ?)
        """,
        (sample_code, lot_id, tray_id, lb, tb, measured_rd, note, _now(), operator),
    )
    conn.commit()
    audit(conn, operator, "sample_open", sample_code, f"lot={lot_id} tray={tray_id}")
    return dict(conn.execute("SELECT * FROM float_samples WHERE sample_code=?", (sample_code,)).fetchone())


def update_sample_source(
    conn: sqlite3.Connection,
    sample_id: int,
    tray_id: int,
    *,
    operator: str,
) -> dict[str, Any]:
    """改取样源。纠绑未确认、源已锁死，或改后不同源，一律拒绝。"""
    require_operator(conn, operator)
    row = conn.execute("SELECT * FROM float_samples WHERE id=?", (sample_id,)).fetchone()
    if not row:
        raise RuleError("取样记录不存在")
    if row["mode"] == "正式":
        raise RuleError("已升正式的取样禁止改源")
    if int(row["source_locked"]):
        raise RuleError("取样源已锁死只读，纠绑确认前禁止改源")
    if pending_binding(conn, int(row["lot_id"])) is not None:
        raise RuleError("存在待确认纠绑，取样源锁死，禁止改源")

    lot = _lot(conn, int(row["lot_id"]))
    new_tray = _tray(conn, tray_id)
    if int(lot["blank_id"]) != int(new_tray["blank_id"]):
        raise RuleError("取样源与浮选批号不同源，禁止改源")

    conn.execute(
        "UPDATE float_samples SET tray_id=?, tray_blank_id=? WHERE id=?",
        (tray_id, int(new_tray["blank_id"]), sample_id),
    )
    conn.commit()
    audit(conn, operator, "sample_source", row["sample_code"], f"tray={tray_id}")
    return dict(conn.execute("SELECT * FROM float_samples WHERE id=?", (sample_id,)).fetchone())


def promote_sample(conn: sqlite3.Connection, sample_id: int, *, operator: str) -> dict[str, Any]:
    """升正式。错源（批号托号不同源、或非当前正式绑定托）一律失败。"""
    require_operator(conn, operator)
    row = conn.execute("SELECT * FROM float_samples WHERE id=?", (sample_id,)).fetchone()
    if not row:
        raise RuleError("取样记录不存在")
    if row["mode"] == "正式":
        raise RuleError("已是正式取样")
    lb = int(row["lot_blank_id"])
    tb = int(row["tray_blank_id"])
    if lb != tb:
        raise RuleError("错源取样禁止进正式表")
    # 再核落库当前关系（防篡改后批次/托被改）
    lot = _lot(conn, int(row["lot_id"]))
    tray = _tray(conn, int(row["tray_id"]))
    if int(lot["blank_id"]) != int(tray["blank_id"]):
        raise RuleError("错源取样禁止进正式表")
    formal = active_binding(conn, int(row["lot_id"]))
    if formal is None or int(formal["tray_id"]) != int(row["tray_id"]):
        raise RuleError("取样托非当前正式绑定托，禁止升正式")
    if pending_binding(conn, int(row["lot_id"])) is not None:
        raise RuleError("存在待确认纠绑，禁止升正式")

    conn.execute(
        "UPDATE float_samples SET mode='正式', promoted_at=? WHERE id=?", (_now(), sample_id)
    )
    conn.commit()
    audit(conn, operator, "sample_formal", row["sample_code"], row["sample_code"])
    return dict(conn.execute("SELECT * FROM float_samples WHERE id=?", (sample_id,)).fetchone())


def list_samples(conn: sqlite3.Connection, lot_id: int | None = None) -> list[dict[str, Any]]:
    sql = """
        SELECT fs.*, fl.lot_code, ct.tray_code
        FROM float_samples fs
        JOIN float_lots fl ON fl.id=fs.lot_id
        JOIN cork_trays ct ON ct.id=fs.tray_id
    """
    if lot_id:
        rows = conn.execute(sql + " WHERE fs.lot_id=? ORDER BY fs.id DESC", (lot_id,)).fetchall()
    else:
        rows = conn.execute(sql + " ORDER BY fs.id DESC LIMIT 100").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["pickable"] = int(d["mode"] == "正式" and int(d["lot_blank_id"]) == int(d["tray_blank_id"]))
        out.append(d)
    return out


def integrity_violations(conn: sqlite3.Connection) -> int:
    """正式表中错源取样计数（同源假象见红）。"""
    return conn.execute(
        """
        SELECT COUNT(*) AS n FROM float_samples
        WHERE mode='正式' AND lot_blank_id <> tray_blank_id
        """
    ).fetchone()["n"]


def formal_sample_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) AS n FROM float_samples WHERE mode='正式'").fetchone()["n"]


def conclusion_publishable(conn: sqlite3.Connection, lot_id: int) -> dict[str, Any]:
    """结论可否发布：存在待确认纠绑、错源正式取样或未确认绑定时一律不可发。"""
    reasons: list[str] = []
    if pending_binding(conn, lot_id) is not None:
        reasons.append("存在待确认纠绑")
    if integrity_violations(conn) > 0:
        reasons.append("存在错源正式取样")
    formal = active_binding(conn, lot_id)
    if formal is None:
        reasons.append("浮选批号未正式绑托")
    elif not int(formal["relation_valid"]):
        reasons.append("正式绑定关系不同源")
    samples = conn.execute(
        "SELECT COUNT(*) AS n FROM float_samples WHERE lot_id=? AND mode='正式'", (lot_id,)
    ).fetchone()["n"]
    if samples == 0:
        reasons.append("无正式取样")
    return {"publishable": not reasons, "reasons": reasons, "formal_samples": samples}


def issue_conclusion(
    conn: sqlite3.Connection,
    *,
    lot_id: int,
    text: str,
    operator: str,
) -> dict[str, Any]:
    """发布结论；门禁不通过则拒绝落库。"""
    require_operator(conn, operator)
    gate = conclusion_publishable(conn, lot_id)
    if not gate["publishable"]:
        raise RuleError("结论不可发：" + "；".join(gate["reasons"]))
    conn.execute(
        "INSERT INTO float_conclusions(lot_id, text, created_at, operator) VALUES(?,?,?,?)",
        (lot_id, text, _now(), operator),
    )
    conn.commit()
    audit(conn, operator, "conclusion_issue", str(lot_id), text[:80])
    return dict(conn.execute("SELECT * FROM float_conclusions ORDER BY id DESC LIMIT 1").fetchone())
