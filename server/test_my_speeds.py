"""내 속도(X-My-Speeds) — 요청 동안만 기준 속도 대신 쓴다 (2026-12-04)."""
from fastapi.testclient import TestClient

import runornot
import subway
import trip


def test_parse_reads_and_clamps():
    got = runornot.parse_my_speeds("walk=1.4,run=2.8")
    assert got["walk"] == 1.4 and got["run"] == 2.8
    assert got["sprint"] == max(runornot.SPEEDS_MPS["sprint"], 2.8 * runornot.MY_SPRINT_OVER_RUN)
    assert runornot.parse_my_speeds("walk=9,run=0.1") == {"walk": 1.9, "run": 1.6, "sprint": runornot.SPEEDS_MPS["sprint"]}


def test_parse_ignores_junk():
    assert runornot.parse_my_speeds(None) is None
    assert runornot.parse_my_speeds("") is None
    assert runornot.parse_my_speeds("sprint=9,walk=abc,run=nan") is None


def test_speed_defaults_then_override_then_reset():
    assert runornot.speed("walk") == runornot.SPEEDS_MPS["walk"]
    base = runornot.times_by_speed(240.0)
    base_walk = trip.walk_sec(37.5, 127.0, 37.501, 127.0)
    token = runornot.use_my_speeds(runornot.parse_my_speeds("walk=1.6,run=3.0"))
    try:
        assert runornot.speed("walk") == 1.6
        mine = runornot.times_by_speed(240.0)
        assert mine["walk"] < base["walk"] and mine["run"] < base["run"]
        assert abs(trip.walk_sec(37.5, 127.0, 37.501, 127.0) - base_walk * 1.2 / 1.6) < 1e-6  # 갈아타며 걷는 시간도
        assert subway.transfer_sec(160.0, "walk") == 100.0
    finally:
        runornot._my_speeds.reset(token)
    assert runornot.speed("walk") == runornot.SPEEDS_MPS["walk"]


def test_header_reaches_endpoint(monkeypatch):
    import main

    seen = []

    @main.app.get("/api/_test_my_speed")
    async def probe():
        seen.append(runornot.speed("walk"))
        return {}

    with TestClient(main.app, base_url="http://localhost") as c:
        c.get("/api/_test_my_speed", headers={"X-My-Speeds": "walk=1.5"})
        c.get("/api/_test_my_speed")
    assert seen == [1.5, runornot.SPEEDS_MPS["walk"]]


def test_shared_walk_segment_cache_uses_base_speed(monkeypatch):
    """갈아타며 걷는 구간의 기억(walkseg)은 여러 사람이 같이 쓴다. 요청의 내 속도로 세면 안 된다."""
    import asyncio

    import runornot_api as ron
    import trip_api

    seen = []

    def fake_ground(*args, **kwargs):
        seen.append(runornot.speed("walk"))
        return {"walk": 100.0}, {"walkSource": "tmap", "crossings": [], "walkPath": []}

    async def fake_walk(client, a, b):
        return {"features": [1]}

    monkeypatch.setattr(ron, "ground_times", fake_ground)
    monkeypatch.setattr(ron, "fetch_walk", fake_walk)
    monkeypatch.setattr(ron, "crosswalks_near", lambda *a: [])
    monkeypatch.setattr(ron, "_remember", lambda *a: None)
    monkeypatch.setattr(ron, "_remembered", lambda *a: None)
    token = runornot.use_my_speeds(runornot.parse_my_speeds("walk=1.8"))
    try:
        asyncio.run(trip_api._walk_segment(None, (37.50, 127.00, 37.505, 127.00), 0.0, [], {}, (False, False)))
    finally:
        runornot._my_speeds.reset(token)
    assert seen == [runornot.SPEEDS_MPS["walk"]]
