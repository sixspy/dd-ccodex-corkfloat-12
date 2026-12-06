"""批次绑托：浮选批号与冲坯托的绑定落库与纠绑。

防错源靠绑定怎么落库，不靠提示条：
- 正式绑定与取样开立必须同源（lot.blank_id == tray.blank_id），
  关系不合法则只能作为「纠绑暂存」落库，且取样主行根本不创建。
- 可疑绑定先记入纠绑暂存托；纠绑确认改源成功后才允许新的取样写入。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from backend import mutex
from backend.policy import audit, blank_row, require_operator
from backend.rules import RuleError


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _relation_valid(conn: sqlite3.Connection, lot_id: int, tray_id: int) -> tuple[bool, int, int]:
    lot = conn.execute("SELECT * FROM float_lots WHERE id=?", (lot_id,)).fetchone()
    tray = conn.execute("SELECT * FROM cork_trays WHERE id=?", (tray_id,)).fetchone()
    if not lot:
        raise RuleError("浮选批号不存在")
    if not tray:
        raise RuleError("冲坯托不存在")
    lot_blank = int(lot["blank_id"])
    tray_blank = int(tray["blank_id"])
    return (lot_blank == tray_blank), lot_blank, tray_blank


def relation_valid(conn: sqlite3.Connection, lot_id: int, tray_id: int) -> bool:
    valid, _, _ = _relation_valid(conn, lot_id, tray_id)
    return valid


def register_tray(
    conn: sqlite3.Connection,
    *,
    tray_code: str,
    blank_id: int,
    operator: str,
    note: str = "",
) -> dict[str, Any]:
    require_operator(conn, operator)
    blank = blank_row(conn, blank_id)
    if not blank:
        raise RuleError("冲坯批次不存在")
    if blank.get("status") == "作废":
        raise RuleError("冲坯批次已作废")
    if conn.execute("SELECT id FROM cork_trays WHERE tray_code=?", (tray_code,)).fetchone():
        raise RuleError("冲坯托号已存在")
    conn.execute(
        """
        INSERT INTO cork_trays(tray_code, blank_id, status, note, created_at, operator)
        VALUES(?,?, '空托', ?, ?, ?)
        """,
        (tray_code, blank_id, note, _now(), operator),
    )
    conn.commit()
    audit(conn, operator, "tray_register", tray_code, blank["batch_code"])
    return dict(conn.execute("SELECT * FROM cork_trays WHERE tray_code=?", (tray_code,)).fetchone())


def register_lot(
    conn: sqlite3.Connection,
    *,
    lot_code: str,
    blank_id: int,
    operator: str,
) -> dict[str, Any]:
    require_operator(conn, operator)
    blank = blank_row(conn, blank_id)
    if not blank:
        raise RuleError("冲坯批次不存在")
    if blank.get("status") == "作废":
        raise RuleError("冲坯批次已作废")
    if conn.execute("SELECT id FROM float_lots WHERE lot_code=?", (lot_code,)).fetchone():
        raise RuleError("浮选批号已存在")
    conn.execute(
        """
        INSERT INTO float_lots(lot_code, blank_id, status, created_at, operator)
        VALUES(?,?, '待绑托', ?, ?)
        """,
        (lot_code, blank_id, _now(), operator),
    )
    conn.commit()
    audit(conn, operator, "float_lot_register", lot_code, blank["batch_code"])
    return dict(conn.execute("SELECT * FROM float_lots WHERE lot_code=?", (lot_code,)).fetchone())


def list_trays(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM cork_trays ORDER BY id").fetchall()]


def list_lots(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM float_lots ORDER BY id").fetchall()]


def list_bindings(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [
        dict(r)
        for r in conn.execute(
            """
            SELECT tb.*, fl.lot_code, ct.tray_code
            FROM tray_bindings tb
            JOIN float_lots fl ON fl.id=tb.lot_id
            JOIN cork_trays ct ON ct.id=tb.tray_id
            ORDER BY tb.id
            """
        ).fetchall()
    ]


def active_binding(conn: sqlite3.Connection, lot_id: int) -> dict[str, Any] | None:
    """该浮选批已落库的正式绑定（若有）。"""
    r = conn.execute(
        "SELECT * FROM tray_bindings WHERE lot_id=? AND state='正式' ORDER BY id DESC LIMIT 1",
        (lot_id,),
    ).fetchone()
    return dict(r) if r else None


def pending_binding(conn: sqlite3.Connection, lot_id: int) -> dict[str, Any] | None:
    """该浮选批的纠绑暂存（若有），源字段在此期间锁死。"""
    r = conn.execute(
        "SELECT * FROM tray_bindings WHERE lot_id=? AND state='纠绑暂存' ORDER BY id DESC LIMIT 1",
        (lot_id,),
    ).fetchone()
    return dict(r) if r else None


def tray_status(conn: sqlite3.Connection, tray_id: int) -> str:
    row = conn.execute("SELECT status FROM cork_trays WHERE id=?", (tray_id,)).fetchone()
    return row["status"] if row else ""


def _has_open_sample(conn: sqlite3.Connection, lot_id: int) -> bool:
    return (
        conn.execute(
            "SELECT id FROM float_samples WHERE lot_id=? AND mode='暂存'", (lot_id,)
        ).fetchone()
        is not None
    )


def bind_tray(
    conn: sqlite3.Connection,
    *,
    lot_id: int,
    tray_id: int,
    operator: str,
    note: str = "",
) -> dict[str, Any]:
    """绑定落库（写事务内原子取批号托号锁，防并发抢绑）。

    - 关系合法、该批无待纠绑、托未被正式占用：落正式绑定。
    - 关系非法 / 已存在可疑绑定 / 托或批已被正式占用：落「纠绑暂存」，
      并把该批现有取样源锁死。两人抢绑时只允许一人成正式。
    """
    require_operator(conn, operator)
    valid, lot_blank, tray_blank = _relation_valid(conn, lot_id, tray_id)
    lot = conn.execute("SELECT * FROM float_lots WHERE id=?", (lot_id,)).fetchone()
    tray = conn.execute("SELECT * FROM cork_trays WHERE id=?", (tray_id,)).fetchone()

    if conn.in_transaction:
        # 调用方已开事务则直接借用；否则自开写事务
        own_tx = False
    else:
        conn.execute("BEGIN IMMEDIATE")
        own_tx = True
    keys = mutex.acquire_bind_locks(conn, lot_id, tray_id, operator)
    try:
        already_bound = active_binding(conn, lot_id)
        pending = pending_binding(conn, lot_id)
        tray_owner = conn.execute(
            "SELECT lot_id FROM tray_bindings WHERE tray_id=? AND state='正式'", (tray_id,)
        ).fetchone()

        if already_bound and int(already_bound["tray_id"]) == int(tray_id):
            raise RuleError("该浮选批号已绑定此托，无需重复绑定")

        if already_bound and not valid:
            # 改绑到不同源托：只能是纠绑提议，落暂存待确认
            state = "纠绑暂存"
        elif already_bound:
            # 改绑到另一同源托：纠绑提议，落暂存待确认
            state = "纠绑暂存"
        elif not valid:
            # 关系不同源：可疑绑定先记入纠绑暂存托
            state = "纠绑暂存"
        elif tray_owner and int(tray_owner["lot_id"]) != lot_id:
            # 托已被其他批正式占用：并发抢绑落败，直接拒绝（不留暂存）
            raise RuleError("冲坯托已被其他浮选批号正式占用")
        elif pending:
            # 已有待确认纠绑则新的提议覆盖旧的，仍走暂存
            state = "纠绑暂存"
        elif _has_open_sample(conn, lot_id):
            # 已有取样但尚无正式绑定：须纠绑确认后再取样
            state = "纠绑暂存"
        else:
            state = "正式"

        if state == "正式":
            conn.execute("UPDATE cork_trays SET status='已绑' WHERE id=?", (tray_id,))
            conn.execute("UPDATE float_lots SET status='已绑托' WHERE id=?", (lot_id,))
        else:
            # 旧暂存提议作废，保证同一批同一刻只有一条待确认纠绑。
            conn.execute(
                "UPDATE tray_bindings SET state='已改绑' WHERE lot_id=? AND state='纠绑暂存'",
                (lot_id,),
            )
            conn.execute("UPDATE float_samples SET source_locked=1 WHERE lot_id=?", (lot_id,))
            conn.execute("UPDATE cork_trays SET status='纠绑暂存' WHERE id=?", (tray_id,))
            conn.execute("UPDATE float_lots SET status='纠绑中' WHERE id=?", (lot_id,))

        conn.execute(
            """
            INSERT INTO tray_bindings(lot_id, tray_id, lot_blank_id, tray_blank_id,
              relation_valid, state, created_at, operator)
            VALUES(?,?,?,?,?,?,?,?)
            """,
            (lot_id, tray_id, lot_blank, tray_blank, 1 if valid else 0, state, _now(), operator),
        )
        binding_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
        mutex.release_bind_locks(conn, keys, operator)
        if own_tx:
            conn.commit()
    except Exception:
        mutex.release_bind_locks(conn, keys, operator)
        if own_tx:
            conn.rollback()
        raise

    audit(
        conn,
        operator,
        "tray_bind" if state == "正式" else "tray_bind_staged",
        lot["lot_code"],
        f"{tray['tray_code']} valid={int(valid)}",
    )
    row = conn.execute("SELECT * FROM tray_bindings WHERE id=?", (binding_id,)).fetchone()
    return dict(row)


def propose_rebind(
    conn: sqlite3.Connection,
    *,
    lot_id: int,
    tray_id: int,
    operator: str,
    note: str = "",
) -> dict[str, Any]:
    """纠绑提议：一律落纠绑暂存，源字段锁死只读，等待确认改源。"""
    return bind_tray(conn, lot_id=lot_id, tray_id=tray_id, operator=operator, note=note)


def confirm_rebind(conn: sqlite3.Connection, binding_id: int, *, operator: str) -> dict[str, Any]:
    """确认纠绑：仅当暂存关系合法（同源）才转正式；否则拒绝。"""
    require_operator(conn, operator)
    binding = conn.execute("SELECT * FROM tray_bindings WHERE id=?", (binding_id,)).fetchone()
    if not binding:
        raise RuleError("绑定记录不存在")
    if binding["state"] != "纠绑暂存":
        raise RuleError("非纠绑暂存记录，无需确认")
    if not int(binding["relation_valid"]):
        raise RuleError("纠绑关系仍不同源，禁止确认改源")

    lot_id = int(binding["lot_id"])
    tray_id = int(binding["tray_id"])
    if conn.in_transaction:
        own_tx = False
    else:
        conn.execute("BEGIN IMMEDIATE")
        own_tx = True
    keys = mutex.acquire_bind_locks(conn, lot_id, tray_id, operator)
    try:
        lot = conn.execute("SELECT * FROM float_lots WHERE id=?", (lot_id,)).fetchone()
        tray = conn.execute("SELECT * FROM cork_trays WHERE id=?", (tray_id,)).fetchone()
        if int(lot["blank_id"]) != int(tray["blank_id"]):
            raise RuleError("纠绑关系仍不同源，禁止确认改源")
        # 托可能已被他人正式占用
        owner = conn.execute(
            "SELECT lot_id FROM tray_bindings WHERE tray_id=? AND state='正式' AND id<>?",
            (tray_id, binding_id),
        ).fetchone()
        if owner:
            raise RuleError("冲坯托已被其他浮选批号正式占用，禁止确认纠绑")

        # 旧正式绑定作废（标记已改绑），新关系转正式
        conn.execute(
            "UPDATE tray_bindings SET state='已改绑' WHERE lot_id=? AND state='正式'", (lot_id,)
        )
        conn.execute(
            "UPDATE tray_bindings SET state='正式', relation_valid=1, confirmed_at=? WHERE id=?",
            (_now(), binding_id),
        )
        conn.execute("UPDATE cork_trays SET status='已绑' WHERE id=?", (tray_id,))
        conn.execute("UPDATE float_lots SET status='已绑托' WHERE id=?", (lot_id,))
        # 源锁定解除；既有取样的历史源字段不动，待下次取样重新落源
        conn.execute("UPDATE float_samples SET source_locked=0 WHERE lot_id=? AND mode='暂存'", (lot_id,))
        mutex.release_bind_locks(conn, keys, operator)
        if own_tx:
            conn.commit()
    except Exception:
        mutex.release_bind_locks(conn, keys, operator)
        if own_tx:
            conn.rollback()
        raise

    audit(conn, operator, "tray_rebind_confirm", lot["lot_code"], tray["tray_code"])
    return dict(conn.execute("SELECT * FROM tray_bindings WHERE id=?", (binding_id,)).fetchone())


def float_page(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """浮选页：批号 + 正式绑定托 + 纠绑暂存托，分别给出同源判定。"""
    out: list[dict[str, Any]] = []
    for lot in conn.execute("SELECT * FROM float_lots ORDER BY id").fetchall():
        formal = active_binding(conn, int(lot["id"]))
        pending = pending_binding(conn, int(lot["id"]))
        formal_tray = (
            conn.execute("SELECT * FROM cork_trays WHERE id=?", (formal["tray_id"],)).fetchone()
            if formal
            else None
        )
        pending_tray = (
            conn.execute("SELECT * FROM cork_trays WHERE id=?", (pending["tray_id"],)).fetchone()
            if pending
            else None
        )
        out.append(
            {
                "lot_id": lot["id"],
                "lot_code": lot["lot_code"],
                "lot_blank_id": lot["blank_id"],
                "bound": bool(formal),
                "formal_tray_id": formal_tray["id"] if formal_tray else None,
                "formal_tray_code": formal_tray["tray_code"] if formal_tray else None,
                "formal_tray_blank_id": formal_tray["blank_id"] if formal_tray else None,
                "same_source": (
                    int(formal_tray["blank_id"]) == int(lot["blank_id"]) if formal_tray else None
                ),
                "pending_tray_id": pending_tray["id"] if pending_tray else None,
                "pending_tray_code": pending_tray["tray_code"] if pending_tray else None,
                "pending_same_source": (
                    int(pending_tray["blank_id"]) == int(lot["blank_id"]) if pending_tray else None
                ),
                "state": "已绑托" if formal else ("纠绑中" if pending else lot["status"]),
            }
        )
    return out
