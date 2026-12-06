"""corkfloat-12 · 测三：两人抢绑都成功（应红）。

批号绑托锁专打并发抢绑。两线程同抢同一「批号+托」：
只能一人落正式绑定，另一人要么撞锁失败、要么落纠绑暂存 ——
绝不出现两人都成正式。
"""
from __future__ import annotations

import threading

import pytest

from backend import mutex
from backend.rules import RuleError
from backend.tray_bind_flow import active_binding, bind_tray, float_page
from tests.f12_common import fresh_conn, lot, register_tray, world


def test_two_racers_on_same_pair_only_one_formal(tmp_path):
    """两人抢绑同一批号+托：都「成功返回」也不可能都成正式。"""
    path = tmp_path / "cf12_race_same.db"
    setup = fresh_conn(path)
    w = world(setup)
    setup.close()

    results: list[dict] = []
    errors: list[Exception] = []
    barrier = threading.Barrier(2)

    def racer(holder: str) -> None:
        c = fresh_conn(path)
        try:
            barrier.wait(timeout=5)
            results.append(bind_tray(c, lot_id=w["l1"], tray_id=w["t1"], operator=holder))
        except Exception as e:  # noqa: BLE001
            errors.append(e)
        finally:
            c.close()

    t1 = threading.Thread(target=racer, args=("corker",))
    t2 = threading.Thread(target=racer, args=("corker2",))
    t1.start()
    t2.start()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert not t1.is_alive() and not t2.is_alive()

    check = fresh_conn(path)
    try:
        formal = check.execute(
            "SELECT COUNT(*) AS n FROM tray_bindings WHERE lot_id=? AND state='正式'",
            (w["l1"],),
        ).fetchone()["n"]
        assert formal <= 1, "两人抢绑不得都成正式"
        # 一人成功，另一人或撞锁失败、或落纠绑暂存；都不算正式
        assert len(results) + len(errors) == 2
        for r in results:
            if r["state"] == "正式":
                assert active_binding(check, w["l1"])["id"] == r["id"]
        for e in errors:
            assert isinstance(e, RuleError)
    finally:
        check.close()


def test_race_on_different_trays_blocks_double_bind(tmp_path):
    """同一批号被两人绑到不同托：也不得同时成两条正式绑定。"""
    path = tmp_path / "cf12_race_diff.db"
    setup = fresh_conn(path)
    w = world(setup, name="R2")
    setup.close()

    outcomes: list[str] = []
    barrier = threading.Barrier(2)

    def racer(tray_id: int) -> None:
        c = fresh_conn(path)
        try:
            barrier.wait(timeout=5)
            outcomes.append(bind_tray(c, lot_id=w["l1"], tray_id=tray_id, operator="corker")["state"])
        except Exception as e:  # noqa: BLE001
            outcomes.append(type(e).__name__)
        finally:
            c.close()

    threads = [
        threading.Thread(target=racer, args=(w["t1"],)),
        threading.Thread(target=racer, args=(w["t2"],)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    check = fresh_conn(path)
    try:
        formal = check.execute(
            "SELECT COUNT(*) AS n FROM tray_bindings WHERE lot_id=? AND state='正式'",
            (w["l1"],),
        ).fetchone()["n"]
        assert formal <= 1
        page = {p["lot_id"]: p for p in float_page(check)}
        assert page[w["l1"]]["pending_tray_id"] in (None, w["t1"], w["t2"])
    finally:
        check.close()


def test_loser_of_same_pair_race_does_not_lock_winner_source(tmp_path):
    """抢绑落败者不得把赢家的正式绑托变成待纠绑。"""
    path = tmp_path / "cf12_race_loser.db"
    setup = fresh_conn(path)
    w = world(setup, name="R4")
    setup.close()

    barrier = threading.Barrier(2)
    out: dict[str, str] = {}

    def racer(holder: str) -> None:
        c = fresh_conn(path)
        try:
            barrier.wait(timeout=5)
            out[holder] = bind_tray(c, lot_id=w["l1"], tray_id=w["t1"], operator=holder)["state"]
        except Exception as e:  # noqa: BLE001
            out[holder] = type(e).__name__
        finally:
            c.close()

    threads = [threading.Thread(target=racer, args=(h,)) for h in ("corker", "corker2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    check = fresh_conn(path)
    try:
        states = sorted(out.values())
        assert "正式" in states, "至少一人应成正式"
        assert states.count("正式") == 1
        # 落败者被拒绝（RuleError），不得留下纠绑暂存
        pending = check.execute(
            "SELECT COUNT(*) AS n FROM tray_bindings WHERE lot_id=? AND state='纠绑暂存'",
            (w["l1"],),
        ).fetchone()["n"]
        assert pending == 0
    finally:
        check.close()


def test_bind_lock_released_after_success(tmp_path):
    path = tmp_path / "cf12_race_lock.db"
    c = fresh_conn(path)
    try:
        w = world(c, name="R3")
        row = bind_tray(c, lot_id=w["l1"], tray_id=w["t1"], operator="corker")
        assert row["state"] == "正式"
        assert mutex.list_locks(c) == [], "绑托成功后不得残留锁"
        # 再次绑同一批同一托：直接拒绝，不得产生第二条正式
        with pytest.raises(RuleError):
            bind_tray(c, lot_id=w["l1"], tray_id=w["t1"], operator="corker")
        n = c.execute(
            "SELECT COUNT(*) AS n FROM tray_bindings WHERE lot_id=? AND state='正式'",
            (w["l1"],),
        ).fetchone()["n"]
        assert n == 1
    finally:
        c.close()
