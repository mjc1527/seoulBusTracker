"""초록불을 타는 길 — TMAP 길과 신호를 넣어 고른 도로망 길 가운데 나은 답 (2026-12-04)."""
import asyncio

import runornot_api as ron


def ans(answer, walk_m=300, **sec):
    return {"answer": answer, "walkM": walk_m, "mySec": {"walk": 250, "run": 140, "sprint": 90, **sec}}


def test_easier_pace_wins():
    assert ron.greener(ans("run"), ans("walk"))
    assert not ron.greener(ans("walk"), ans("run"))


def test_same_pace_needs_real_gain():
    assert ron.greener(ans("run", run=140), ans("run", run=115))
    assert not ron.greener(ans("run", run=140), ans("run", run=130))


def test_suspiciously_short_graph_route_is_ignored():
    assert not ron.greener(ans("run", walk_m=300), ans("walk", walk_m=250))
    assert ron.greener(ans("run", walk_m=300), ans("walk", walk_m=280))


def test_unknown_answers_never_switch():
    assert not ron.greener(ans("unknown"), ans("walk"))
    assert not ron.greener(ans("run"), None)


def test_pick_marks_green():
    assert ron.pick_green(ans("run"), ans("walk"))["greenRoute"] is True
    assert "greenRoute" not in ron.pick_green(ans("walk"), ans("run"))


def test_green_walk_skips_osm_and_missing(monkeypatch):
    called = []

    async def fake(start, end):
        called.append(1)
        return {"properties": {"source": "osm"}}

    monkeypatch.setattr(ron, "osm_walk", fake)
    osm = {"properties": {"source": "osm"}}
    assert asyncio.run(ron.green_walk((0, 0), (1, 1), None)) is None
    assert asyncio.run(ron.green_walk((0, 0), (1, 1), osm)) is None
    assert called == []
    assert asyncio.run(ron.green_walk((0, 0), (1, 1), {"features": [1]})) == osm
