"""corkfloat-12 并发抢绑演示：两进程/两线程同抢同一批号+托。

用法：
    CORKFLOAT_DB=/tmp/race.db python -I scripts/race_cf_f12_batch.py

输出谁落正式、谁落纠绑暂存或撞锁；断言正式绑定至多一条。
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend import db  # noqa: E402
from backend.blank_flow import register_blank  # noqa: E402
from backend.rules import RuleError  # noqa: E402
from backend.tray_bind_flow import (  # noqa: E402
    active_binding,
    bind_tray,
    float_page,
    register_lot,
    register_tray,
)


def _setup(path: Path) -> dict[str, int]:
    conn = db.connect(path)
    db.apply_schema(conn)
    for uid, name in ((1, "corker"), (3, "corker2")):
        conn.execute(
            "INSERT OR IGNORE INTO users(id, username, password, display_name, role) "
            "VALUES(?,?,?,?, 'corker')",
            (uid, name, "float-demo", name),
        )
    b1 = register_blank(conn, batch_code="RACE-A", forest_lot="并发林", grain_count=900, nominal_mm=24, operator="corker")["id"]
    t1 = register_tray(conn, tray_code="RACE-T-A", blank_id=b1, operator="corker")["id"]
    l1 = register_lot(conn, lot_code="RACE-FL-A", blank_id=b1, operator="corker")["id"]
    conn.commit()
    conn.close()
    return {"b1": int(b1), "t1": int(t1), "l1": int(l1)}


def main() -> int:
    path = Path(os.environ.get("CORKFLOAT_DB") or tempfile.mkstemp(suffix=".db")[1])
    w = _setup(path)

    results: list[tuple[str, str]] = []
    errors: list[tuple[str, str]] = []
    barrier = threading.Barrier(2)

    def racer(holder: str) -> None:
        c = db.connect(path)
        try:
            barrier.wait(timeout=5)
            row = bind_tray(c, lot_id=w["l1"], tray_id=w["t1"], operator=holder)
            results.append((holder, row["state"]))
        except RuleError as e:
            errors.append((holder, str(e)))
        except Exception as e:  # noqa: BLE001
            errors.append((holder, f"{type(e).__name__}: {e}"))
        finally:
            c.close()

    threads = [threading.Thread(target=racer, args=(h,)) for h in ("corker", "corker2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    check = db.connect(path)
    formal = check.execute(
        "SELECT COUNT(*) AS n FROM tray_bindings WHERE lot_id=? AND state='正式'", (w["l1"],)
    ).fetchone()["n"]
    page = {p["lot_id"]: p for p in float_page(check)}
    check.close()

    print(f"db={path}")
    for holder, state in results:
        print(f"  {holder}: 返回 {state}")
    for holder, msg in errors:
        print(f"  {holder}: 拒绝 {msg}")
    print(f"正式绑定条数={formal}  浮选页 bound={page[w['l1']]['bound']}")
    if formal > 1:
        print("FAIL：两人抢绑都成正式")
        return 1
    print("OK：正式绑定唯一")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
