"""심야버스 직접 잇기 (trip.night_running · join_night · trip_api._night) — 2026-12-04"""
import asyncio
from datetime import datetime

import trip
import trip_api
from runornot import Stop
from trip import is_night_route, join_night, night_catch, night_running


def stop(seq, sid, lat, lng):
    return Stop(seq, sid, sid, f"정류소{sid}", lat, lng, "", 0.0, 0.0)


# ---------------------------------------------------------------- 운행 시간
def test_night_route_names():
    assert is_night_route("N64") and is_night_route("심야A21")
    assert not is_night_route("742") and not is_night_route("새벽A504") and not is_night_route("")


def test_running_across_midnight():
    first, last = "20261204234000", "20261205031500"   # N64: 23:40 첫차, 03:15 막차
    assert not night_running(first, last, 23 * 60)          # 첫차 전
    assert night_running(first, last, 23 * 60 + 50)
    assert night_running(first, last, 1 * 60 + 15)
    assert night_running(first, last, 5 * 60 + 30)          # 막차가 노선을 도는 중 (막차 + 150분 = 05:45)
    assert not night_running(first, last, 6 * 60)
    assert not night_running(first, last, 14 * 60)


def test_running_unknown_times():
    assert not night_running("              ", "20261205031500", 60)
    assert not night_running(None, None, 60)


# ---------------------------------------------------------------- 직접 잇기
START, DEST = (37.4963, 126.9575), (37.5547, 126.9707)


def line(prefix, a, b, n, seq0=1):
    """a에서 b까지 곧게 n개 정류소"""
    return [stop(seq0 + k, f"{prefix}{k}", a[0] + (b[0] - a[0]) * k / (n - 1), a[1] + (b[1] - a[1]) * k / (n - 1))
            for k in range(n)]


def test_direct_ride():
    stops = line("a", (START[0] + 0.001, START[1]), (DEST[0] - 0.001, DEST[1]), 20)
    out = join_night([("1", "N1")], [], {"1": stops}, START, DEST)
    assert len(out) == 1 and len(out[0].legs) == 1
    leg = out[0].legs[0]
    assert (leg.route_name, leg.board_id, leg.alight_id) == ("N1", "a0", "a19")


def test_wrong_direction_is_not_used():
    stops = line("a", (DEST[0] - 0.001, DEST[1]), (START[0] + 0.001, START[1]), 20)   # 목적지 → 내 위치로 가는 노선
    assert join_night([("1", "N1")], [], {"1": stops}, START, DEST) == []


def test_one_transfer():
    mid = (37.5200, 126.9300)
    first = line("a", (START[0] + 0.001, START[1]), mid, 10)
    second = line("b", (mid[0] + 0.001, mid[1]), (DEST[0] - 0.001, DEST[1]), 10)
    out = join_night([("1", "N1")], [("2", "N2")], {"1": first, "2": second}, START, DEST)
    assert len(out) == 1
    a, b = out[0].legs
    assert (a.route_name, a.board_id, a.alight_id) == ("N1", "a0", "a9")
    assert (b.route_name, b.board_id, b.alight_id) == ("N2", "b0", "b9")


def test_transfer_too_far_apart():
    first = line("a", (START[0] + 0.001, START[1]), (37.5200, 126.9300), 10)
    second = line("b", (37.5200, 126.9500), (DEST[0] - 0.001, DEST[1]), 10)   # 약 1.8 km 떨어져 있다
    assert join_night([("1", "N1")], [("2", "N2")], {"1": first, "2": second}, START, DEST) == []


# ---------------------------------------------------------------- 실시간 도착으로 고르기
def arr(stop_id, seq, *pairs):
    """정류소 줄 하나. pairs = 남은 초, 차량 ID, 남은 초, 차량 ID ..."""
    item = {"stId": stop_id, "staOrd": str(seq)}
    for n, k in enumerate(range(0, len(pairs), 2), start=1):
        item.update({f"traTime{n}": str(pairs[k]), f"vehId{n}": pairs[k + 1], f"arrmsg{n}": "곧 도착"})
    return item


def test_catch_uses_real_arrivals():
    s0 = stop(1, "a0", *START)
    catch = night_catch({"1": [arr("a0", 1, 120, "v1", 1500, "v2")]}, now=None)
    assert catch("1", s0, 0) == 120          # 이번 차를 탄다
    assert catch("1", s0, 300) == 1500       # 이번 차는 놓치고 다음 차
    assert catch("2", s0, 300) == 300 + trip.NIGHT_BUS_WAIT_SEC   # 예측이 없는 노선만 어림


def test_transfer_picked_by_real_wait():
    """같은 곳에서 갈아탈 N2·N3 가운데, 정류소 수로는 N2가 빠르지만 N2는 40분 뒤에 와서 N3을 고른다"""
    mid = (37.5200, 126.9300)
    first = line("a", (START[0] + 0.001, START[1]), mid, 10)
    fast = line("b", (mid[0] + 0.001, mid[1]), (DEST[0] - 0.001, DEST[1]), 10)
    slow = line("c", (mid[0] + 0.001, mid[1]), (DEST[0] - 0.001, DEST[1]), 14)
    arrivals = {"1": [arr("a0", 1, 60, "v1")], "2": [arr("b0", 1, 3000, "v2")], "3": [arr("c0", 1, 1000, "v3")]}
    out = join_night([("1", "N1")], [("2", "N2"), ("3", "N3")], {"1": first, "2": fast, "3": slow}, START, DEST,
                     max_joined=1, catch=night_catch(arrivals, now=None))
    assert [l.route_name for l in out[0].legs] == ["N1", "N3"]


# ---------------------------------------------------------------- 시각으로 거르기 (바깥 API는 가짜)
def run_night(monkeypatch, hour, info):
    calls = []

    async def near(client, lat, lng, night=False):
        assert night
        return [("1", "N1")]

    async def route_info(client, rid):
        calls.append(rid)
        return [info]

    async def stops(client, rid):
        return [{"seq": str(s.seq), "station": s.stop_id, "arsId": s.ars_id, "stationNm": s.name,
                 "gpsY": str(s.lat), "gpsX": str(s.lng), "direction": "", "fullSectDist": "0", "sectSpd": "0"}
                for s in line("a", (START[0] + 0.001, START[1]), (DEST[0] - 0.001, DEST[1]), 20)]

    monkeypatch.setattr(trip_api, "near_routes", near)
    monkeypatch.setattr(trip_api.ron, "fetch_route_info", route_info)
    async def arrivals(client, rid):
        return [arr("a0", 1, 600, "v1")]

    monkeypatch.setattr(trip_api.ron, "fetch_stops", stops)
    monkeypatch.setattr(trip_api.ron, "fetch_arrivals", arrivals)
    now = datetime(2026, 12, 5, hour, 10, tzinfo=trip_api.ron.KST).timestamp()
    return asyncio.run(trip_api._night(None, START, DEST, now)), calls


N64 = {"firstBusTm": "20261204234000", "lastBusTm": "20261205031500"}


def test_night_in_service(monkeypatch):
    out, calls = run_night(monkeypatch, 1, N64)
    assert calls == ["1"] and len(out) == 1 and out[0].legs[0].route_name == "N1"


def test_night_out_of_service(monkeypatch):
    out, _ = run_night(monkeypatch, 22, N64)   # 22:10, 첫차 전
    assert out == []


def test_daytime_calls_nothing(monkeypatch):
    out, calls = run_night(monkeypatch, 14, N64)
    assert out == [] and calls == []
