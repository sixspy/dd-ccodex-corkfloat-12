"""corkfloat-12 测试公共夹具：浮选批号 / 冲坯托 / 绑托 / 取样。

夹具开场即「错绑仍取样」：浮选批 FL-A 的批号挂到 B 批的冲坯托 T-B，
随后仍尝试开取样 —— 验证错源关系不得落成取样主行、更不得进正式表。
"""
from __future__ import annotations

import sqlite3

from backend import db
from backend.blank_flow import register_blank
from backend.float_sample_flow import (  # noqa: F401
    conclusion_publishable,
    formal_sample_count,
    integrity_violations,
    issue_conclusion,
    list_samples,
    open_sample,
    promote_sample,
    update_sample_source,
)
from backend.tray_bind_flow import (  # noqa: F401
    active_binding,
    bind_tray,
    confirm_rebind,
    float_page,
    list_bindings,
    list_lots,
    list_trays,
    pending_binding,
    propose_rebind,
    register_lot,
    register_tray,
    relation_valid,
    tray_status,
)


def fresh_conn(path) -> sqlite3.Connection:
    conn = db.connect(path)
    db.apply_schema(conn)
    for name in ("corker", "corker2"):
        conn.execute(
            "INSERT OR IGNORE INTO users(id, username, password, display_name, role) "
            "VALUES(?,?,?,?, 'corker')",
            (1 if name == "corker" else 3, name, "float-demo", name),
        )
    conn.execute(
        "INSERT OR IGNORE INTO users(id, username, password, display_name, role) "
        "VALUES(2, 'viewer', 'float-demo', 'viewer', 'viewer')"
    )
    conn.commit()
    return conn


def blank(conn, code: str, *, grain_count: int = 1800, nominal_mm: float = 24.0) -> int:
    return int(
        register_blank(
            conn,
            batch_code=code,
            forest_lot="测试林",
            grain_count=grain_count,
            nominal_mm=nominal_mm,
            operator="corker",
        )["id"]
    )


def tray(conn, code: str, blank_id: int) -> int:
    return int(register_tray(conn, tray_code=code, blank_id=blank_id, operator="corker")["id"])


def lot(conn, code: str, blank_id: int) -> int:
    return int(register_lot(conn, lot_code=code, blank_id=blank_id, operator="corker")["id"])


def world(conn, name: str = "CF12") -> dict[str, int]:
    """两批冲坯、各一托、各一浮选批号；尚无绑定。"""
    b1 = blank(conn, f"{name}-A")
    b2 = blank(conn, f"{name}-B")
    t1 = tray(conn, f"{name}-T-A", b1)
    t2 = tray(conn, f"{name}-T-B", b2)
    l1 = lot(conn, f"{name}-FL-A", b1)
    l2 = lot(conn, f"{name}-FL-B", b2)
    return {"b1": b1, "b2": b2, "t1": t1, "t2": t2, "l1": l1, "l2": l2}


def misbind_first(conn, name: str = "CF12") -> dict[str, int]:
    """错绑仍取样夹具开场：FL-A 挂到 B 批的冲坯托 T-B。"""
    w = world(conn, name)
    w["binding_id"] = int(
        bind_tray(conn, lot_id=w["l1"], tray_id=w["t2"], operator="corker")["id"]
    )
    return w
