"""걸어서만 가는 길(trip_api._walk_only)의 답 (2026-12-04)."""
import asyncio

import runornot_api as ron
import trip_api
import usage_log


def _walk(monkeypatch):
    async def no_walk(client, start, end):
        return None   # 걷는 길을 못 받음 → 곧은 거리
    monkeypatch.setattr(ron, "fetch_walk", no_walk)
    monkeypatch.setattr(ron, "crosswalks_near", lambda key, lat, lng: [])
    return asyncio.run(trip_api._walk_only((37.5, 127.0), (37.503, 127.002), 1_000_000.0, 0.0))


def test_walk_only_carries_a_ticket_for_crossing_records(monkeypatch):
    # 걸으며 건넌 횡단보도 기록은 표가 있어야 받는다 (crossing_log.take). 걸어서만 가는 답에도 표를 붙인다
    monkeypatch.setattr(usage_log, "_sign_key", lambda: b"test-key")
    got = _walk(monkeypatch)
    t = usage_log.read_ticket(got["ticket"])
    assert t is not None and t["mode"] == "walk" and t["said"] == "walkonly" and "slackSec" not in t


def test_walk_only_without_store_has_no_ticket(monkeypatch):
    monkeypatch.setattr(usage_log, "_sign_key", lambda: None)
    assert _walk(monkeypatch)["ticket"] is None
