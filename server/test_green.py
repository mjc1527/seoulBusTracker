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


def test_a_route_that_knows_less_about_its_signals_does_not_win():
    # 2026-12-04 사당로: TMAP 길은 실시간(live), 도로망 길은 같은 횡단보도를 자료 숫자(data, 짧은 빨강)로 계산했다
    live = {**ans("run", run=140), "crossings": [{"kind": "signal", "source": "live"}]}
    data = {**ans("run", run=100), "crossings": [{"kind": "signal", "source": "data"}]}
    unknown = {**ans("run", run=100), "crossings": [{"kind": "unknown", "source": None}]}
    assert not ron.greener(live, data)
    assert not ron.greener(live, unknown)
    # 아는 만큼이 같거나 더 많으면 예전처럼 견준다
    slow_data = {**ans("run", run=140), "crossings": [{"kind": "signal", "source": "data"}]}
    assert ron.greener(slow_data, {**ans("run", run=100), "crossings": [{"kind": "signal", "source": "learned"}]})


# 우리 도로망 길 (2026-12-06): 걷는 길은 이제 거의 도로망 길이라, 신호를 안 본 가장 짧은 길과 견줘 알린다
def line(*pts):
    return {"properties": {"source": "osm"}, "features": [{"geometry": {"type": "LineString", "coordinates": [list(p) for p in pts]}}]}


def test_plain_walk_only_for_osm_and_only_when_different(monkeypatch):
    asked = []

    async def fake(start, end, signals=True):
        asked.append(signals)
        return line((0, 0), (1, 1))

    monkeypatch.setattr(ron, "osm_walk", fake)
    assert asyncio.run(ron.plain_walk((0, 0), (1, 1), None)) is None
    assert asyncio.run(ron.plain_walk((0, 0), (1, 1), {"features": [1]})) is None          # TMAP 길은 green_walk가 본다
    assert asyncio.run(ron.plain_walk((0, 0), (1, 1), line((0, 0), (1, 1)))) is None      # 같은 길이면 견줄 것이 없다
    assert asyncio.run(ron.plain_walk((0, 0), (1, 1), line((0, 0), (0, 1), (1, 1)))) == line((0, 0), (1, 1))
    assert asked == [False, False]                                                       # 신호를 보지 않고 구한다


def test_mark_green_keeps_route_and_marks_only_real_gain():
    chosen = ans("walk", walk_m=320)
    assert ron.mark_green(chosen, ans("run"))["greenRoute"] is True
    assert ron.mark_green(chosen, ans("run"))["walkM"] == 320                           # 길은 그대로
    assert "greenRoute" not in ron.mark_green(ans("run"), ans("walk"))
    assert "greenRoute" not in ron.mark_green(chosen, None)
