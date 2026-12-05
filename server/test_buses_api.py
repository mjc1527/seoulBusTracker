"""GET /api/buses/{노선ID} — 지금 자리 앞당기기(predict.py)를 붙인 응답의 테스트. 서울시 API는 부르지 않는다."""
import os

os.environ.setdefault("SEOUL_BUS_KEY", "test-key")
os.environ["DB_PATH"] = ""
os.environ["COUNTDOWN"] = "0"
os.environ["PRINT_BUSES"] = "0"

import time  # noqa: E402
from datetime import datetime  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from shapely.geometry import LineString  # noqa: E402

import main  # noqa: E402

ROUTE = "100100118"
# 북 → 남으로 곧게 약 1.1 km (노선 진행 방향이 남쪽)
NORTH, SOUTH = (37.5000, 126.9500), (37.4900, 126.9500)
LINE = LineString([main.to_m(lng, lat) for lat, lng in (NORTH, SOUTH)])


def item(lat, lng, sec_ago):
    tm = datetime.fromtimestamp(time.time() - sec_ago, main.KST).strftime("%Y%m%d%H%M%S")
    return main.normalize({"vehId": "1", "plainNo": "서울70사1234", "gpsY": lat, "gpsX": lng, "busType": 1,
                           "stopFlag": 0, "sectOrd": 1, "dataTm": tm, "isrunyn": "1"})


@pytest.fixture
def client(monkeypatch):
    main._hits.clear()
    main.cache.clear()
    main.route_state.clear()
    main.route_speed.clear()
    monkeypatch.setattr(main, "ALLOWED_ROUTES", set())
    monkeypatch.setattr(main, "PRINT_BUSES", False)
    main.path_cache[ROUTE] = (time.monotonic(), LINE)
    replies = []

    async def fake_fetch(route_id):
        return [replies.pop(0)]

    async def fake_line(route_id):
        return LINE

    monkeypatch.setattr(main, "fetch_route", fake_fetch)
    monkeypatch.setattr(main, "get_line", fake_line)
    c = TestClient(main.app, base_url="http://localhost")
    c.replies = replies
    yield c
    main.path_cache.pop(ROUTE, None)


def test_a_moving_bus_is_moved_ahead_along_the_line(client):
    client.replies += [item(37.4990, 126.9500, 30), item(37.4980, 126.9500, 10)]  # 20초에 약 111 m 남쪽으로
    first = client.get(f"/api/buses/{ROUTE}").json()["buses"][0]
    assert first["estimated"] is False and first["ahead"] == []    # 첫 좌표는 방향을 모르니 그대로
    main.cache.clear()                                              # 다음 호출에서 다시 받게
    bus = client.get(f"/api/buses/{ROUTE}").json()["buses"][0]
    assert bus["estimated"] is True
    assert bus["lat"] < bus["rawLat"]                               # 남쪽(진행 방향)으로 앞당겨졌다
    gone_m = (bus["rawLat"] - bus["lat"]) * 111_000
    assert gone_m == pytest.approx(main.predict.K * (111 / 20) * 10, rel=0.15)  # 0.6 × 노선 속도 × 10초
    lats = [a[1] for a in bus["ahead"]]
    assert [a[0] for a in bus["ahead"]] == list(main.predict.AHEAD_SEC)
    assert lats == sorted(lats, reverse=True) and lats[0] < bus["lat"]
    assert "lineM" not in bus and "dataTs" not in bus
    # 예측 구간(띠): 0·10·20·30초 뒤마다, 노선 위 예측 자리 둘레. 앞으로 더 길다
    assert [b[0] for b in bus["band"]] == list(main.predict.BAND_SEC)
    now_band = bus["band"][0][1]
    assert now_band[0][0] > bus["lat"] > now_band[-1][0]             # 뒤(북) ~ 예측 자리 ~ 앞(남)
    assert (now_band[0][0] - bus["lat"]) < (bus["lat"] - now_band[-1][0])
    assert all(b[1][0][0] <= bus["rawLat"] + 2e-6 for b in bus["band"])   # 받은 좌표보다 뒤(북)로는 안 그린다


def test_a_stopped_bus_stays_where_it_was_seen(client):
    client.replies += [item(37.4980, 126.9500, 30), item(37.49801, 126.9500, 10)]  # 1 m만 움직임 → 정차
    client.get(f"/api/buses/{ROUTE}")
    main.cache.clear()
    bus = client.get(f"/api/buses/{ROUTE}").json()["buses"][0]
    assert bus["stopped"] is True and bus["estimated"] is False and bus["ahead"] == []
    assert bus["band"] == []   # 첫 좌표부터 서 있어 방향을 모르면 띠도 없다


def test_a_bus_that_stops_gets_a_band_only_ahead(client):
    client.replies += [item(37.4990, 126.9500, 50), item(37.4980, 126.9500, 30), item(37.49801, 126.9500, 10)]
    for _ in range(3):  # 달리다가(남쪽) 선다
        bus = client.get(f"/api/buses/{ROUTE}").json()["buses"][0]
        main.cache.clear()
    assert bus["stopped"] is True and bus["estimated"] is False
    band = bus["band"][0][1]
    assert band[0][0] == pytest.approx(bus["lat"], abs=2e-6)          # 받은 자리에서 시작해
    assert all(p[0] <= bus["lat"] + 2e-6 for p in band)               # 앞(남)쪽으로만
    assert (bus["lat"] - band[-1][0]) * 111_000 == pytest.approx(235, rel=0.05)  # 10~20초 전 좌표: 앞 235 m


def test_a_bus_going_against_the_line_is_not_moved(client):
    client.replies += [item(37.4980, 126.9500, 30), item(37.4990, 126.9500, 10)]  # 북쪽으로 = 노선과 반대
    client.get(f"/api/buses/{ROUTE}")
    main.cache.clear()
    bus = client.get(f"/api/buses/{ROUTE}").json()["buses"][0]
    assert bus["estimated"] is False


def test_the_cache_keeps_a_route_for_20_seconds():
    assert main.TTL == 20


def _first_report(client, monkeypatch, next_stop):
    """첫 보고 하나만 받은 버스. next_stop = (위도, 경도)는 다음 정류소의 자리."""
    import runornot
    stop = runornot.Stop(2, "S2", "01002", "다음", next_stop[0], next_stop[1], "남쪽", 0.0, 0.0)

    async def fake_stops(route_id):
        return {2: stop}                                                 # item()의 sectOrd는 1 → 다음 정류소는 순번 2

    monkeypatch.setattr(main, "stops_by_seq", fake_stops)
    client.replies.append(item(37.4990, 126.9500, 10))
    return client.get(f"/api/buses/{ROUTE}").json()["buses"][0]


def test_first_report_gets_a_band_toward_the_next_stop(client, monkeypatch):
    """좌표를 한 번만 받은 버스도 다음 정류소 쪽이 노선 방향이면 띠를 바로 그린다 (2026-12-04). 앞당기지는 않는다."""
    bus = _first_report(client, monkeypatch, (37.4950, 126.9500))       # 다음 정류소가 남쪽(노선 방향)
    assert bus["bearing"] is None and bus["estimated"] is False
    band = bus["band"][0][1]
    assert band[0][0] == pytest.approx(bus["lat"], abs=2e-6)          # 받은 자리에서 시작해
    assert all(p[0] <= bus["lat"] + 2e-6 for p in band)               # 앞(남)쪽으로만


def test_first_report_toward_the_other_way_gets_no_band(client, monkeypatch):
    bus = _first_report(client, monkeypatch, (37.4995, 126.9500))       # 다음 정류소가 북쪽(반대 방향)
    assert bus["band"] == []


def test_next_stop_comes_from_the_section_order():
    """다음 정류소는 sectOrd + 1. 30 m 안이면 그다음(sectOrd + 2) 쪽 방향, 그것도 없으면 None."""
    import runornot
    near = runornot.Stop(6, "S6", "", "", 37.49995, 126.95, "", 0.0, 0.0)    # 5 m 남쪽
    after = near._replace(seq=7, lat=37.5000, lng=126.9520)                  # 176 m 동쪽
    bus = {"sectOrd": 5, "rawLat": 37.5000, "rawLng": 126.9500}
    assert main.next_stop_bearing(bus, {6: near._replace(lat=37.4990)}) == pytest.approx(180, abs=1)
    assert main.next_stop_bearing(bus, {6: near, 7: after}) == pytest.approx(90, abs=1)
    assert main.next_stop_bearing(bus, {6: near}) is None
    assert main.next_stop_bearing({**bus, "sectOrd": None}, {6: near, 7: after}) is None
