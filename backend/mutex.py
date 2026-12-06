"""批次写锁：冲坯 / 浮选槽 / 垛位争用。"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from backend.rules import RuleError


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def acquire(conn: sqlite3.Connection, lock_key: str, holder: str, note: str = "") -> dict:
    row = conn.execute("SELECT * FROM flow_locks WHERE lock_key=?", (lock_key,)).fetchone()
    if row and row["holder"] != holder:
        raise RuleError(f"锁已被 {row['holder']} 占用")
    conn.execute(
        """
        INSERT INTO flow_locks(lock_key, holder, note, since)
        VALUES(?,?,?,?)
        ON CONFLICT(lock_key) DO UPDATE SET holder=excluded.holder, note=excluded.note, since=excluded.since
        """,
        (lock_key, holder, note, _now()),
    )
    conn.commit()
    return dict(conn.execute("SELECT * FROM flow_locks WHERE lock_key=?", (lock_key,)).fetchone())


def release(conn: sqlite3.Connection, lock_key: str, holder: str) -> None:
    row = conn.execute("SELECT * FROM flow_locks WHERE lock_key=?", (lock_key,)).fetchone()
    if not row:
        return
    if row["holder"] != holder:
        raise RuleError("无权释放他人持有的锁")
    conn.execute("DELETE FROM flow_locks WHERE lock_key=?", (lock_key,))
    conn.commit()


def list_locks(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM flow_locks ORDER BY lock_key")]


def touch(conn: sqlite3.Connection, lock_key: str, holder: str) -> None:
    """续租：仅持有人可刷新时间戳。"""
    row = conn.execute("SELECT * FROM flow_locks WHERE lock_key=?", (lock_key,)).fetchone()
    if not row:
        raise RuleError("锁不存在")
    if row["holder"] != holder:
        raise RuleError("非持有人无法续租")
    conn.execute("UPDATE flow_locks SET since=? WHERE lock_key=?", (_now(), lock_key))
    conn.commit()


def bind_lock_keys(lot_id: int, tray_id: int) -> list[str]:
    """批号与托号两把锁，按固定顺序取，避免交叉抢绑死锁。"""
    return sorted([f"tray_bind:lot:{lot_id}", f"tray_bind:tray:{tray_id}"])


def acquire_bind_locks(conn: sqlite3.Connection, lot_id: int, tray_id: int, holder: str) -> list[str]:
    """在 BEGIN IMMEDIATE 写事务内原子取绑托锁。

    调用方须已开启 BEGIN IMMEDIATE；本函数在同一事务内置锁，
    冲突（他人持有）时抛 RuleError，由其回滚。不得单独 commit。
    """
    keys = bind_lock_keys(lot_id, tray_id)
    ts = _now()
    for key in keys:
        row = conn.execute("SELECT * FROM flow_locks WHERE lock_key=?", (key,)).fetchone()
        if row and row["holder"] != holder:
            raise RuleError(f"批次绑托锁争用：{key} 已被 {row['holder']} 占用")
    for key in keys:
        conn.execute(
            """
            INSERT INTO flow_locks(lock_key, holder, note, since)
            VALUES(?,?,?,?)
            ON CONFLICT(lock_key) DO UPDATE SET holder=excluded.holder, note=excluded.note, since=excluded.since
            """,
            (key, holder, "绑托", ts),
        )
    return keys


def release_bind_locks(conn: sqlite3.Connection, keys: list[str], holder: str) -> None:
    """同事务内释放绑托锁；不 commit。"""
    for key in keys:
        conn.execute("DELETE FROM flow_locks WHERE lock_key=? AND holder=?", (key, holder))