"""trip.py (목적지 경로의 계산)와 trip_api.py (주소)의 테스트. 바깥 API는 부르지 않는다.

응답은 2026-12-02에 본 실제 응답의 모양만 본떠 지어낸 값이다.
"""
from datetime import datetime

import time

import pytest

import runornot
import trip
from trip import (Candidate, catch_after, frontier, parse_candidates, parse_places, plan, rank, reach_sec,
                  sec_per_stop, stop_order, vehicle_etas)
from arrivals import Arrival, KST

NOW = datetime(2026, 12, 2, 14, 0, 0, tzinfo=KST).timestamp()
MADE = "2026-12-02 14:00:00.0"   # 도착 예측이 만들어진 시각 = NOW (묵지 않았다)


def leg(route="100100081", name="506", fid="119000073", tid="101000007", rail=None):
    return {"routeId": route, "routeNm": name, "fid": fid, "fname": "탈곳", "fx": "126.9537", "fy": "37.4964",
            "tid": tid, "tname": "내릴곳", "tx": "126.9729", "ty": "37.5553", "railLinkList": rail}


def row(st_id, seq, veh1="", t1=None, veh2="", t2=None, msg1="5분후[3번째 전]", msg2="12분후[7번째 전]"):
    return {"stId": st_id, "staOrd": str(seq), "mkTm": MADE,
            "vehId1": veh1 or "0", "traTime1": str(t1) if t1 is not None else "0", "arrmsg1": msg1,
            "vehId2": veh2 or "0", "traTime2": str(t2) if t2 is not None else "0", "arrmsg2": msg2}


# 노선 하나: 10번(탈 곳) … 20번(내릴 곳). 버스 A는 10번에 300초, 14번에 700초 뒤(정류소 하나에 100초).
ROUTE_ITEMS = [
    row("119000073", 10, "A", 300, "B", 900),
    row("x12", 12, "A", 500),
    row("x14", 14, "A", 700),
    row("101000007", 20, "C", 60),
]


# ---------------------------------------------------------------- 응답 읽기
def test_parse_places_keeps_only_rows_with_coordinates():
    items = [{"poiNm": "서울역", "gpsX": "126.972", "gpsY": "37.558"},
             {"poiNm": "좌표없음", "gpsX": None, "gpsY": "37.5"},
             {"poiNm": "", "gpsX": "126.9", "gpsY": "37.5"},
             {"poiNm": "바깥", "gpsX": "0", "gpsY": "0"}]
    assert parse_places(items) == [trip.Place("서울역", 37.558, 126.972)]
    assert parse_places(items)[0].addr == ""


def test_parse_candidates_keeps_bus_and_subway_and_drops_duplicates():
    items = [
        {"time": "37", "distance": "8096", "pathList": [leg()]},
        {"time": "37", "distance": "8096", "pathList": [leg()]},                       # 똑같은 후보
        # 지하철 구간도 읽는다 (2026-12-02부터). routeId가 null이고 railLinkList가 지나는 정거장마다 하나
        {"time": "40", "distance": "9000", "pathList": [leg(), leg(route=None, name="2호선", rail=[{}, {}, {}])]},
        {"time": "45", "distance": "9000", "pathList": [leg(route=None, name="모르는경전철", rail=[{}])]},  # 모르는 노선 → 뺀다
        {"time": "54", "distance": "14000", "pathList": [leg(name="040"), leg(route="100100057", name="360")]},
    ]
    got = parse_candidates(items)
    assert [tuple(l.route_name for l in c.legs) for c in got] == [("506",), ("506", "2호선"), ("040", "360")]
    assert got[0].api_min == 37 and got[0].legs[0].board_lat == pytest.approx(37.4964)
    sub = got[1].legs[1]
    assert (sub.mode, sub.line, sub.hops, sub.route_id) == ("subway", "2", 3, "subway:2")
    assert got[0].legs[0].mode == "bus"


def test_parse_candidates_accepts_a_single_leg_given_as_a_dict():
    assert len(parse_candidates([{"time": "10", "distance": "1", "pathList": leg()}])) == 1


# ---------------------------------------------------------------- 도착 예측에서 읽기
def test_stop_order_finds_the_alighting_stop_after_boarding():
    items = [row("S", 3), row("T", 5), row("S", 9)]
    assert stop_order(items, "S") == 3
    assert stop_order(items, "S", after=3) == 9
    assert stop_order(items, "nope") is None


def test_sec_per_stop_from_one_bus_seen_at_several_stops():
    etas = vehicle_etas(ROUTE_ITEMS, NOW)
    assert etas["A"] == [(10, 300), (12, 500), (14, 700)]
    assert sec_per_stop(etas) == 100


def test_sec_per_stop_falls_back_when_no_bus_is_seen_twice():
    assert sec_per_stop({"A": [(10, 300)]}) == trip.DEFAULT_SEC_PER_STOP


def test_reach_sec_extends_from_the_last_stop_where_the_bus_is_listed():
    etas = vehicle_etas(ROUTE_ITEMS, NOW)
    assert reach_sec(etas, "A", 12, 10, 300, 100) == (500, False)          # 나와 있다
    assert reach_sec(etas, "A", 20, 10, 300, 100) == (700 + 6 * 100, True)  # 14번에서 6정거장 늘림
    assert reach_sec(etas, None, 20, 10, 300, 100) == (300 + 10 * 100, True)  # 버스를 모른다: 탈 곳에서 늘림


def test_stop_pace_uses_each_stretchs_own_time():
    # A: 10→11은 60초, B: 11→14를 600초(구간마다 200초, 막히는 곳). 노선 가운데 값 하나로는 이 차이를 못 본다
    etas = {"A": [(10, 100), (11, 160)], "B": [(11, 50), (14, 650)]}
    pace = trip.stop_pace(etas)
    assert pace.seg == {10: 60, 11: 200, 12: 200, 13: 200}
    assert pace.travel(10, 14) == 60 + 3 * 200
    assert pace.travel(14, 16) == 2 * pace.rate                     # 자료 없는 구간은 가운데 값
    assert trip.stop_pace(etas, skip="B").seg == {10: 60}            # 그 차 자신의 값은 빼고 잴 수 있다


def test_buses_behind_extends_with_the_stretch_times():
    etas = {"A": [(10, 100), (11, 160)], "B": [(11, 50), (14, 650)], "C": [(9, 40)]}
    got = trip.buses_behind(etas, 14, trip.stop_pace(etas), {"B"})
    # C는 9번에 40초. 9→10은 자료가 없어 가운데 값, 10→11은 60초, 11→14는 200초씩
    assert [a.veh_id for a in got] == ["A", "C"]
    assert got[1].eta_sec == 40 + trip.stop_pace(etas).rate + 60 + 600


def arr(veh, eta):
    return Arrival(veh, eta, None, "", False)


def test_catch_after_takes_the_first_bus_with_margin():
    margin = runornot.MARGIN_SEC
    assert catch_after([arr("A", 100), arr("B", 500)], 100 - margin) == (100, "A", False)
    assert catch_after([arr("A", 100), arr("B", 500)], 101 - margin) == (500, "B", False)


def test_catch_after_extends_by_headway_when_both_buses_are_missed():
    # 두 대가 400초 간격이다. 1,000초 뒤에 서 있으면 900, 1,300초의 버스가 있다고 본다.
    assert catch_after([arr("A", 100), arr("B", 500)], 1000 - runornot.MARGIN_SEC) == (1300, None, True)


def test_catch_after_with_no_buses_waits_half_a_default_headway():
    sec, veh, guess = catch_after([], 100)
    assert veh is None and guess and sec == 100 + runornot.MARGIN_SEC + trip.DEFAULT_HEADWAY_SEC / 2


# ---------------------------------------------------------------- 후보 하나
ONE = parse_candidates([{"time": "30", "distance": "5000", "pathList": [leg()]}])[0]
DEST_AT_ALIGHT = (37.5553, 126.9729)   # 내릴 곳 그대로 (마지막 걷기 0초)


def first(answer="walk", walk=200):
    return {"answer": answer, "mySec": {"walk": walk, "run": walk / 2, "sprint": walk / 3}}


def test_plan_catches_this_bus_when_the_answer_says_go():
    p = plan(ONE, first("run"), {"100100081": ROUTE_ITEMS}, DEST_AT_ALIGHT, NOW)
    l = p["legs"][0]
    assert l["boardInSec"] == 300 and l["board"]["seq"] == 10 and l["alight"]["seq"] == 20
    assert l["alightInSec"] == 700 + 6 * 100 and l["estimated"]
    assert p["totalSec"] == 1300 and p["endWalkSec"] == 0


def test_plan_takes_the_next_bus_when_this_one_is_missed():
    # 놓친다는 답은 전속력으로도 이번 버스(300초)에 못 닿는다는 뜻이다. 그러면 걷는 시간도 그보다 길다(400초).
    p = plan(ONE, first("miss", walk=400), {"100100081": ROUTE_ITEMS}, DEST_AT_ALIGHT, NOW)
    assert p["legs"][0]["boardInSec"] == 900                     # 다음 버스 B
    assert p["legs"][0]["alightInSec"] == 900 + 10 * 100         # B는 다른 곳에 안 나온다: 탈 곳에서 늘림


@pytest.mark.parametrize("answer", ["unknown", "far", None])
def test_plan_cannot_rank_without_a_usable_first_answer(answer):
    p = plan(ONE, None if answer is None else first(answer), {"100100081": ROUTE_ITEMS}, DEST_AT_ALIGHT, NOW)
    assert p["totalSec"] is None


def test_plan_cannot_rank_when_the_stop_is_not_in_the_arrivals():
    assert plan(ONE, first(), {"100100081": []}, DEST_AT_ALIGHT, NOW)["totalSec"] is None


def test_plan_with_a_transfer_waits_for_the_next_routes_bus():
    two = parse_candidates([{"time": "54", "distance": "1", "pathList": [
        leg(), leg(route="100100057", name="360", fid="101000007", tid="T2")]}])[0]
    second_items = [row("101000007", 5, "X", 1000, "Y", 1500), row("T2", 9, "Y", 1900)]
    p = plan(two, first("walk"), {"100100081": ROUTE_ITEMS, "100100057": second_items}, DEST_AT_ALIGHT, NOW)
    a, b = p["legs"]
    assert a["alightInSec"] == 1300
    # 같은 정류소에서 갈아탄다(걷기 0초). 1,300 + 여유 30초 뒤에 오는 첫 버스는 Y(1,500초).
    assert b["walkToSec"] == 0 and b["boardInSec"] == 1500 and b["waitSec"] == 200
    assert b["alightInSec"] == 1900 and not b["estimated"]
    assert (a["busSource"], b["busSource"], p["unsureLegs"]) == ("live", "live", [])


def test_plan_marks_a_transfer_bus_that_is_not_a_real_vehicle():
    # 갈아탈 정류소에 두 대(X 1,000초·Y 1,200초)뿐인데 1,300초에 내린다. 앞 정류소에 보이는 차도 없다.
    # 다음 버스는 배차 간격(200초)으로 1,400초라고 칠 수밖에 없다 → 실제 차가 아니라고 표시한다 (2026-12-03 "가서 버스가 안 오면?")
    two = parse_candidates([{"time": "54", "distance": "1", "pathList": [
        leg(), leg(route="100100057", name="360", fid="101000007", tid="T2")]}])[0]
    second_items = [row("101000007", 5, "X", 1000, "Y", 1200), row("T2", 9, "Y", 1600)]
    p = plan(two, first("walk"), {"100100081": ROUTE_ITEMS, "100100057": second_items}, DEST_AT_ALIGHT, NOW)
    b = p["legs"][1]
    assert b["boardInSec"] == 1400 and b["busSource"] == "headway" and b["estimated"]
    assert p["unsureLegs"] == [1]


def test_rank_puts_routes_on_real_buses_before_any_route_on_a_guessed_bus():
    def p(total, name, unsure=()):
        return {"totalSec": total, "apiMinutes": 30, "legs": [{"routeName": name}], "unsureLegs": list(unsure)}
    got = rank([p(1000, "guess", [0]), p(3000, "real slow"), p(1200, "real"), p(None, "unknown")])
    assert [x["legs"][0]["routeName"] for x in got] == ["real", "real slow", "guess", "unknown"]


def test_rank_puts_unknown_last_and_keeps_one_per_route_numbers():
    def p(total, api, names):
        return {"totalSec": total, "apiMinutes": api, "legs": [{"routeName": n} for n in names]}
    got = rank([p(None, 10, ["1"]), p(900, 30, ["2"]), p(800, 40, ["3"]), p(850, 40, ["3"])])
    assert [(x["totalSec"], x["legs"][0]["routeName"]) for x in got] == [(800, "3"), (900, "2"), (None, "1")]


# ---------------------------------------------------------------- 주소 (바깥을 부르지 않는다)
@pytest.fixture
def client(monkeypatch):
    import os
    os.environ.setdefault("SEOUL_BUS_KEY", "test-key")
    os.environ["DB_PATH"] = ""
    os.environ["COUNTDOWN"] = "0"
    from fastapi.testclient import TestClient
    import main
    import runornot_api as ron
    import trip_api
    main._hits.clear()
    ron._cache.clear()

    async def fake_seoul(client, kind, op, params):
        if op == "getLocationInfo":
            return [{"poiNm": "서울역", "gpsX": "126.972", "gpsY": "37.558"}]
        return [{"time": "30", "distance": "5000", "pathList": [leg()]}]

    async def fake_arrivals(client, route_id):
        return ROUTE_ITEMS

    async def fake_walk(client, start, end):
        return None   # 걷는 길이 없으면 남북 + 동서 거리로 계산한다

    async def no_tmap(client, word):
        return None   # TMAP 장소 검색은 부르지 않는다 (.env에 키가 있어도). 쓰는 테스트에서 따로 바꿔 끼운다

    monkeypatch.setattr(trip_api, "_seoul", fake_seoul)
    async def no_stinfo(client, op, params, key):
        return None   # 근처 정류소·노선(정류소정보조회)도 부르지 않는다. 안 막으면 테스트가 서울시 서버를 실제로 불러
                      # 한 번에 1~2초, 느릴 땐 몇 분씩 걸렸다 (2026-12-04)

    monkeypatch.setattr(trip_api, "_tmap_places", no_tmap)
    monkeypatch.setattr(trip_api, "_stinfo", no_stinfo)
    monkeypatch.setattr(ron, "fetch_arrivals", fake_arrivals)
    monkeypatch.setattr(ron, "fetch_walk", fake_walk)
    # 가짜 도착 예측은 NOW(12-02 14:00)에 만든 것이다. 서버의 "지금"도 NOW로 고정해야 날짜·시각과 상관없이 같은 답이 나온다
    import types
    monkeypatch.setattr(trip_api, "time", types.SimpleNamespace(time=lambda: NOW))
    return TestClient(main.app, base_url="http://localhost")


def test_places_endpoint(client):
    got = client.get("/api/places", params={"q": "서울역"})
    assert got.status_code == 200
    assert got.json() == {"places": [{"name": "서울역", "lat": 37.558, "lng": 126.972, "addr": "", "kind": ""}]}


def test_places_rejects_an_empty_query(client):
    assert client.get("/api/places", params={"q": " "}).status_code == 400


def test_trip_endpoint_returns_ranked_candidates(client):
    got = client.post("/api/trip", json={"lat": 37.4960, "lng": 126.9537, "destLat": 37.5553, "destLng": 126.9729})
    assert got.status_code == 200
    cands = got.json()["candidates"]
    assert len(cands) == 1 and cands[0]["legs"][0]["routeName"] == "506"
    assert cands[0]["first"]["answer"] in ("walk", "run", "sprint", "tight", "miss", "unlikely", "unknown")


def test_trip_rejects_a_position_outside_korea(client):
    assert client.post("/api/trip", json={"lat": 0, "lng": 0, "destLat": 37.5, "destLng": 127}).status_code == 422


def test_places_with_no_result_is_an_empty_list_and_tries_a_shorter_word(client, monkeypatch):
    import trip_api
    asked = []

    async def fake_seoul(client, kind, op, params):
        asked.append(params["stSrch"])
        if params["stSrch"] == "숭실대":
            return [{"poiNm": "숭실대입구역", "gpsX": "126.9537", "gpsY": "37.4964"}]
        return []   # "결과가 없습니다"

    monkeypatch.setattr(trip_api, "_seoul", fake_seoul)
    got = client.get("/api/places", params={"q": "숭실대학교"})
    assert got.status_code == 200 and [p["name"] for p in got.json()["places"]] == ["숭실대입구역"]
    assert asked == ["숭실대학교", "숭실대"]
    assert client.get("/api/places", params={"q": "없는곳"}).json() == {"places": []}


def test_no_result_header_is_not_a_failure():
    import trip_api
    assert trip_api._no_result({"msgHeader": {"headerCd": "4", "headerMsg": "결과가 없습니다."}})
    assert not trip_api._no_result({"msgHeader": {"headerCd": "0"}})
    assert not trip_api._no_result(None)


def test_trip_with_no_route_returns_no_candidates(client, monkeypatch):
    import trip_api

    async def fake_seoul(client, kind, op, params):
        return []

    monkeypatch.setattr(trip_api, "_seoul", fake_seoul)
    got = client.post("/api/trip", json={"lat": 37.4960, "lng": 126.9537, "destLat": 37.5553, "destLng": 126.9729})
    assert got.status_code == 200 and got.json() == {"candidates": [], "walk": None}   # 멀어서 걷는 길도 없다


def test_plan_does_not_guess_when_the_transfer_route_has_no_buses():
    # 새벽 버스처럼 지금 다니지 않는 노선으로 갈아타는 후보. 기다리는 시간을 어림하지 않고 계산하지 못한 것으로 둔다.
    two = parse_candidates([{"time": "30", "distance": "1", "pathList": [
        leg(), leg(route="101000010", name="새벽A504", fid="101000007", tid="T2")]}])[0]
    p = plan(two, first("walk"), {"100100081": ROUTE_ITEMS, "101000010": [row("101000007", 5), row("T2", 9)]},
             DEST_AT_ALIGHT, NOW)
    assert p["totalSec"] is None and p["problem"] == "갈아탈 새벽A504번 버스 정보가 없어요"


# ---------------------------------------------------------------- 프런티어
def test_frontier_lists_every_catchable_bus_at_the_stop_in_arrival_order():
    # 같은 정류소(10번)에서 타는 두 노선. A노선: 300초·900초 버스, B노선: 500초 버스. 모두 20번에서 내린다.
    b_items = [row("119000073", 10, "Q", 500), row("x12", 12, "Q", 600), row("101000007", 20, "Q", 1500)]
    cands = parse_candidates([
        {"time": "30", "distance": "1", "pathList": [leg()]},
        {"time": "30", "distance": "1", "pathList": [leg(route="100100999", name="B")]},
    ])
    arrivals = {"100100081": ROUTE_ITEMS, "100100999": b_items}
    got = frontier(cands, "119000073", first("walk", walk=200), arrivals, DEST_AT_ALIGHT, NOW)
    # A의 300초 버스는 20번에 1,300초, B의 500초 버스는 1,500초(나와 있다), A의 900초 버스는 1,900초.
    assert [(e["routeName"], e["vehId"], e["totalSec"]) for e in got] == [("506", "A", 1300), ("B", "Q", 1500),
                                                                          ("506", "B", 1900)]
    assert got[0]["answer"] == "walk" and got[0]["busEtaSec"] == 300


def test_frontier_drops_buses_you_cannot_reach():
    # 걸어서 400초, 전속력으로 133초. 300초 버스는 걸어서는 못 타지만 뛰면 탄다. 100초 버스는 전속력으로도 못 탄다.
    items = [row("119000073", 10, "A", 100, "B", 300), row("101000007", 20, "B", 1300)]
    got = frontier([ONE], "119000073", first("walk", walk=400), {"100100081": items}, DEST_AT_ALIGHT, NOW)
    assert [(e["vehId"], e["answer"]) for e in got] == [("B", "run")]


def test_frontier_ignores_candidates_that_board_elsewhere():
    elsewhere = parse_candidates([{"time": "30", "distance": "1", "pathList": [leg(fid="OTHER")]}])
    assert frontier(elsewhere, "119000073", first(), {"100100081": ROUTE_ITEMS}, DEST_AT_ALIGHT, NOW) == []


def test_trip_endpoint_returns_a_frontier_for_the_best_stop(client):
    got = client.post("/api/trip", json={"lat": 37.4960, "lng": 126.9537, "destLat": 37.5553, "destLng": 126.9729})
    front = got.json()["frontier"]
    assert front["stop"]["id"] == "119000073"
    assert [o["vehId"] for o in front["options"]] in (["A", "B"], ["B"])


def test_frontier_endpoint_recomputes_from_the_candidates_sent_back(client):
    cand = client.post("/api/trip", json={"lat": 37.4960, "lng": 126.9537, "destLat": 37.5553,
                                          "destLng": 126.9729}).json()["candidates"][0]
    body = {"lat": 37.4964, "lng": 126.9537, "destLat": 37.5553, "destLng": 126.9729, "stopId": "119000073",
            "candidates": [{"legs": cand["legs"], "apiMinutes": 30}]}
    got = client.post("/api/frontier", json=body)
    assert got.status_code == 200 and got.json()["options"][0]["vehId"] == "A"


def test_frontier_endpoint_rejects_a_stop_no_candidate_boards_at(client):
    cand = client.post("/api/trip", json={"lat": 37.4960, "lng": 126.9537, "destLat": 37.5553,
                                          "destLng": 126.9729}).json()["candidates"][0]
    body = {"lat": 37.4964, "lng": 126.9537, "destLat": 37.5553, "destLng": 126.9729, "stopId": "999",
            "candidates": [{"legs": cand["legs"]}]}
    assert client.post("/api/frontier", json=body).status_code == 400


# ---------------------------------------------------------------- TMAP 장소 검색
POI_RESPONSE = {"searchPoiInfo": {"totalCount": "2", "pois": {"poi": [
    {"name": "숭실대학교", "frontLat": "37.49546206", "frontLon": "126.95677501", "noorLat": "37.49640641",
     "noorLon": "126.95741381", "upperAddrName": "서울", "middleAddrName": "동작구", "lowerAddrName": "상도동"},
    {"name": "좌표 없음", "frontLat": "", "frontLon": "", "noorLat": None, "noorLon": None},
]}}}


def test_parse_pois_uses_the_entrance_and_builds_an_address():
    assert trip.parse_pois(POI_RESPONSE) == [trip.Place("숭실대학교", 37.49546206, 126.95677501, "서울 동작구 상도동")]


def test_parse_pois_falls_back_to_the_building_centre_and_ignores_bad_shapes():
    one = {"searchPoiInfo": {"pois": {"poi": {"name": "가운데만", "noorLat": "37.5", "noorLon": "127.0"}}}}
    assert trip.parse_pois(one) == [trip.Place("가운데만", 37.5, 127.0, "")]
    assert trip.parse_pois(None) == [] and trip.parse_pois({"error": 1}) == []


@pytest.mark.parametrize("biz, kind", [
    # 2026-12-02 실제 TMAP 응답의 업종 이름
    (("교통편의", "교통시설", "지하철역", "1호선"), "subway"),
    (("교통편의", "교통시설", "기차역", "KTX정차역"), "train"),
    (("교통편의", "자동차시설", "주차장", "공영주차장"), "parking"),
    (("공공편의", "교육기관", "대학교", "대학교"), "school"),
    (("건물/시설", "구역내시설물", "학교내시설물", "기타"), "school"),
    (("생활편의", "음식점", "한식", "갈비/고깃집"), "food"),
    # 카페는 음식점 안에 있어도 카페로
    (("생활편의", "음식점", "카페", "커피전문점"), "cafe"),
    (("생활편의", "기타시설", "", ""), "other"),
    ((None, None, None, None), ""),
])
def test_place_kind(biz, kind):
    assert trip.place_kind(*biz) == kind


def test_parse_pois_station_exit_is_a_subway_place():
    # 2026-12-05 "숭입 2번출구가 건물이야?": 출구는 업종이 지하철역이 아니어서 기타(🏢)로 나왔다
    poi = {"name": "숭실대입구역 2번출구", "frontLat": "37.4957", "frontLon": "126.9539",
           "upperBizName": "교통편의", "middleBizName": "기타", "lowerBizName": "", "detailBizName": ""}
    assert trip.parse_pois({"searchPoiInfo": {"pois": {"poi": [poi]}}})[0].kind == "subway"
    poi["name"] = "숭실대입구역 1번 출입구"
    assert trip.parse_pois({"searchPoiInfo": {"pois": {"poi": [poi]}}})[0].kind == "subway"
    poi["name"] = "출구없는방"
    assert trip.parse_pois({"searchPoiInfo": {"pois": {"poi": [poi]}}})[0].kind == "other"


def test_parse_pois_keeps_the_kind():
    poi = {"name": "서울역[수도권1호선]", "frontLat": "37.555", "frontLon": "126.972",
           "upperBizName": "교통편의", "middleBizName": "교통시설", "lowerBizName": "지하철역", "detailBizName": "1호선"}
    got = trip.parse_pois({"searchPoiInfo": {"pois": {"poi": [poi]}}})
    assert got[0].kind == "subway" and got[0]._asdict()["kind"] == "subway"


def test_places_uses_tmap_first(client, monkeypatch):
    import trip_api

    async def fake_tmap(client, word):
        return trip.parse_pois(POI_RESPONSE)

    async def no_seoul(*args):
        raise AssertionError("TMAP이 찾았으면 서울시는 부르지 않는다")

    monkeypatch.setattr(trip_api, "_tmap_places", fake_tmap)
    monkeypatch.setattr(trip_api, "_seoul_places", no_seoul)
    got = client.get("/api/places", params={"q": "숭실대학교"}).json()["places"]
    assert got == [{"name": "숭실대학교", "lat": 37.49546206, "lng": 126.95677501, "addr": "서울 동작구 상도동", "kind": ""}]


@pytest.mark.parametrize("tmap", [None, []])   # TMAP이 실패했거나, 아무것도 못 찾았을 때
def test_places_falls_back_to_seoul(client, monkeypatch, tmap):
    import trip_api

    async def fake_tmap(client, word):
        return tmap

    monkeypatch.setattr(trip_api, "_tmap_places", fake_tmap)
    got = client.get("/api/places", params={"q": "서울역"}).json()["places"]
    assert [p["name"] for p in got] == ["서울역"]   # 위 client 고정의 가짜 서울시 응답


def test_missed_at_lists_the_buses_you_cannot_reach():
    # 걸어서 400초, 전속력으로 133초. 100초 버스는 전속력 + 여유 30초로도 늦다. 300초 버스는 탈 수 있다.
    items = [row("119000073", 10, "A", 100, "B", 300), row("101000007", 20, "B", 1300)]
    got = trip.missed_at([ONE], "119000073", first("walk", walk=400), {"100100081": items}, NOW)
    assert got == [{"vehId": "A", "routeId": "100100081", "routeName": "506", "busEtaSec": 100}]


def test_trip_frontier_includes_missed(client):
    front = client.post("/api/trip", json={"lat": 37.4960, "lng": 126.9537, "destLat": 37.5553,
                                           "destLng": 126.9729}).json()["frontier"]
    assert "missed" in front and isinstance(front["missed"], list)


# ---------------------------------------------------------------- 타고 가는 동안
def test_ride_stops_lists_the_stops_ahead_with_times():
    # A를 10번에서 탔다. A는 12번에 500초, 14번에 700초로 나와 있다. 20번(내릴 곳)은 늘려 잡는다(정류소 하나 100초).
    items = [row("119000073", 10, "A", 300), row("x11", 11, "A", 400, msg1="곧 도착"), row("x12", 12, "A", 500),
             row("x14", 14, "A", 700), row("101000007", 20, "C", 60)]
    for it in items:
        it["stNm"] = "정류소" + it["staOrd"]
    got = trip.ride_stops(items, "A", 10, "101000007", NOW)
    assert got["alightSeq"] == 20
    assert [(s["seq"], s["etaSec"], s["estimated"]) for s in got["stops"]] == [
        (11, 400, False), (12, 500, False), (14, 700, False), (20, 1300, True)]
    assert got["stops"][-1]["name"] == "정류소20"


def test_ride_stops_drops_stops_the_bus_has_passed():
    items = [row("119000073", 10), row("x11", 11), row("x12", 12, "A", 60), row("101000007", 13, "A", 160)]
    got = trip.ride_stops(items, "A", 10, "101000007", NOW)
    assert [s["seq"] for s in got["stops"]] == [12, 13]
    assert got["prev"] == {"seq": 11, "id": "x11", "name": ""}   # 지금 11번과 12번 사이 (2026-12-05)


def test_ride_stops_without_the_bus_gives_stops_without_times():
    items = [row("119000073", 10), row("x11", 11), row("101000007", 12)]
    got = trip.ride_stops(items, "Z", 10, "101000007", NOW)
    assert [(s["seq"], s["etaSec"]) for s in got["stops"]] == [(11, None), (12, None)]
    assert got["prev"] is None


def test_ride_stops_prev_is_the_board_stop_or_the_last_one_passed():
    # 막 떠났다: 다음 정류소부터 나오면 방금 지난 것은 탄 정류소
    items = [row("119000073", 10), row("x11", 11, "A", 30), row("x12", 12, "A", 90), row("101000007", 14)]
    for it in items:
        it["stNm"] = "정류소" + it["staOrd"]
    got = trip.ride_stops(items, "A", 10, "101000007", NOW)
    assert got["prev"]["name"] == "정류소10" and got["stops"][0]["seq"] == 11
    # 여러 곳을 지났다: 가장 늦게 지난 것 하나만 (그 앞은 화면에 없다)
    items = [row("119000073", 10), row("x11", 11), row("x12", 12), row("x13", 13, "A", 40), row("101000007", 14, "A", 100)]
    for it in items:
        it["stNm"] = "정류소" + it["staOrd"]
    got = trip.ride_stops(items, "A", 10, "101000007", NOW)
    assert got["prev"]["name"] == "정류소12" and [s["seq"] for s in got["stops"]] == [13, 14]
    # 아직 탄 정류소에 있다(탄 정류소에 그 차가 나온다): 지난 곳이 없다 — 화면은 탄 정류소 이름을 쓴다
    items = [row("119000073", 10, "A", 10), row("x11", 11, "A", 60), row("101000007", 12)]
    got = trip.ride_stops(items, "A", 10, "101000007", NOW)
    assert got["prev"] is None and got["stops"][0]["seq"] == 11


def test_ride_endpoint(client):
    got = client.get("/api/ride", params={"routeId": "100100081", "vehId": "A", "boardSeq": 10,
                                          "alightId": "101000007"})
    assert got.status_code == 422   # 차량 ID는 숫자만 받는다
    got = client.get("/api/ride", params={"routeId": "100100081", "vehId": "123", "boardSeq": 10,
                                          "alightId": "101000007"})
    assert got.status_code == 200 and got.json()["alightSeq"] == 20


def test_trip_to_a_near_place_says_walk_without_asking_seoul(client, monkeypatch):
    import trip_api
    async def no_seoul(*a, **k):
        raise AssertionError("가까우면 서울시를 부르지 않는다")
    monkeypatch.setattr(trip_api, "_seoul", no_seoul)
    got = client.post("/api/trip", json={"lat": 37.4963, "lng": 126.9575, "destLat": 37.4965, "destLng": 126.9577}).json()
    assert got["candidates"] == [] and 0 < got["walkSec"] < 120


# ---------------------------------------------------------------- 지하철 구간 (2026-12-02)
import subway as _subway  # noqa: E402
import subway_data as _sd  # noqa: E402


def _subway_ctx(trains):
    """7호선 세 역 (숭실대입구 - 남성 - 이수). 역 사이 120초 (기본값)."""
    adj = {"7": {"숭실대입구": {"남성"}, "남성": {"숭실대입구", "이수"}, "이수": {"남성"}}}
    net = _sd.Network(adj, {}, {}, {})
    return trip.SubwayCtx(net, None, [], [], {"숭실대입구": trains})


def _train(no, lo, toward="남성 방면"):
    return _subway.TrainArrival(no, "1007", "상행", "", "장암", lo, lo + 60, "99", "", False, False, "", "", toward)


SUB_LEG = trip.Leg("subway:7", "7호선", "27400", "숭실대입구", 37.4963, 126.9536,
                   "27380", "이수", 37.4867, 126.9821, mode="subway", line="7", hops=2)


def test_plan_subway_leg_uses_the_train_toward_the_next_station():
    ctx = _subway_ctx([_train("7001", 600), _train("7002", 120, toward="상도 방면")])
    first = {"answer": "walk", "mySec": {"walk": 400, "run": 250, "sprint": 200}}
    p = trip.plan(trip.Candidate((SUB_LEG,), 20, 3000), first, {}, (37.4867, 126.9821), 0, subway=ctx)
    leg = p["legs"][0]
    assert leg["mode"] == "subway" and leg["toward"] == "남성 방면"
    assert leg["stations"] == ["숭실대입구", "남성", "이수"]
    assert leg["trainNo"] == "7001"                       # 상도 방면 열차는 반대쪽이라 고르지 않는다
    assert leg["boardInSec"] == 630 and leg["alightInSec"] == 630 + 240
    assert p["totalSec"] > leg["alightInSec"]             # 나가는 시간 + 걸어가는 시간이 붙는다


def test_plan_subway_without_ctx_says_why():
    first = {"answer": "walk", "mySec": {"walk": 400, "run": 250, "sprint": 200}}
    p = trip.plan(trip.Candidate((SUB_LEG,), 20, 3000), first, {}, (37.4867, 126.9821), 0, subway=None)
    assert p["totalSec"] is None and p["problem"]


def test_plan_subway_at_night_without_trains_is_off_hours():
    # 2026-12-06 01:16 숭실대레지던스홀 → 고속터미널: 7호선이 끊겼는데 배차 간격으로 어림해 1등이었다
    first = {"answer": "walk", "mySec": {"walk": 400, "run": 250, "sprint": 200}}
    cand = trip.Candidate((SUB_LEG,), 20, 3000)
    night = _subway_ctx([_train("7002", 120, toward="상도 방면")])._replace(off_hours_check=True)
    p = trip.plan(cand, first, {}, (37.4867, 126.9821), 0, subway=night)
    assert p["totalSec"] is None and p["offHours"] and p["problem"] == "7호선은 지금 운행하지 않아요"
    day = _subway_ctx([])                                 # 낮에는 열차가 안 보여도 배차 간격으로 어림한다 (API가 잠깐 비었을 수 있다)
    assert trip.plan(cand, first, {}, (37.4867, 126.9821), 0, subway=day)["totalSec"] is not None
    unasked = trip.SubwayCtx(night.net, None, [], [], {}, True)   # 실시간을 받지 않은 역이면 끊겼다고 단정하지 않는다
    assert not trip.plan(cand, first, {}, (37.4867, 126.9821), 0, subway=unasked)["offHours"]
    running = {"totalSec": 6000, "apiMinutes": 90, "legs": [{"routeName": "N64"}]}
    assert trip.rank([p, running]) == [running]


def test_subway_off_hours_window():
    import trip_api
    from datetime import datetime
    import runornot_api as ron
    at = lambda h, m: datetime(2026, 12, 6, h, m, tzinfo=ron.KST).timestamp()
    assert trip_api.subway_off_hours(at(1, 16)) and trip_api.subway_off_hours(at(0, 0))
    assert not trip_api.subway_off_hours(at(5, 30)) and not trip_api.subway_off_hours(at(23, 50))


def test_catch_train_skips_trains_that_close_before_i_arrive():
    trains = [_train("a", 100), _train("b", 400)]
    assert trip.catch_train(trains, 300)[:2] == (430, "b")
    eta, no, guess = trip.catch_train(trains, 1000)       # 둘 다 놓치면 배차 간격으로 늘려 잡는다
    assert no is None and guess and eta + _subway.DOOR_OPEN_SEC >= 1000


def test_subway_frontier_splits_catchable_and_missed_trains():
    ctx = _subway_ctx([_train("7001", 60), _train("7002", 600)])
    first = {"answer": "walk", "mySec": {"walk": 400, "run": 250, "sprint": 200}}
    options, missed = trip.subway_frontier([trip.Candidate((SUB_LEG,), 20, 3000)], "27400", first, ctx, {},
                                           (37.4867, 126.9821), 0)
    assert [o["vehId"] for o in options] == ["7002"]
    assert options[0]["mode"] == "subway" and options[0]["toward"] == "남성 방면"
    assert [m["vehId"] for m in missed] == ["7001"]


# ---------------------------------------------------------------- 갈아타러 걷는 길·마지막에 걷는 길
def test_plan_uses_walks_found_in_advance_for_the_last_walk():
    dest = (37.5600, 126.9729)   # 내릴 곳에서 북쪽으로 약 520 m
    plain = plan(ONE, first("run"), {"100100081": ROUTE_ITEMS}, dest, NOW)
    assert plain["endCrossings"] is None and plain["endWalkSec"] == round(trip.walk_sec(37.5553, 126.9729, *dest))
    marks = [{"lat": 37.557, "lng": 126.9729, "kind": "signal"}]
    walks = {trip.seg_key(37.5553, 126.9729, *dest): {"sec": 600.0, "crossings": marks}}
    p = plan(ONE, first("run"), {"100100081": ROUTE_ITEMS}, dest, NOW, walks=walks)
    assert p["endWalkSec"] == 600 and p["endCrossings"] == marks
    assert p["totalSec"] == plain["totalSec"] - plain["endWalkSec"] + 600


def test_walk_segments_skip_the_same_stop_and_the_first_walk():
    two = parse_candidates([{"time": "40", "distance": "6000", "pathList": [
        leg(), leg(route="100100082", name="750A", fid="101000007", tid="102000001")]}])[0]
    # 같은 정류소에서 갈아타면 걷는 구간이 없다. 남는 것은 마지막 정류소 → 목적지 하나
    assert trip.walk_segments(two, (37.6, 126.98)) == [(37.5553, 126.9729, 37.6, 126.98)]


# ---------------------------------------------------------------- 다시 계산할 후보 고르기 (2026-12-03)
def _cand(route, fid, tid, minutes, sub=None):
    legs = [trip.Leg(route, route, fid, "탈곳", 37.49, 126.96, tid, "내릴곳", 37.5, 126.96)]
    if sub:
        legs.append(trip.Leg("subway:7", "7호선", tid, "역", 37.5, 126.96, sub, "고속터미널", 37.5, 127.0, "subway", "7", 5))
    return Candidate(tuple(legs), float(minutes), 0.0)


def test_pick_candidates_counts_one_path_once_and_cuts_by_time():
    # 정보과학관 → 고속터미널 (2026-12-03 실제 응답의 모양): 버스 번호만 다른 같은 길이 앞자리를 차지하고, 남성역 길은 12번째
    same = [_cand(r, "레지던스홀", "숭실대입구", 22, sub="T") for r in ("742", "752", "040", "6019")]
    middle = [_cand(r, "중문", "숭실대입구", 26, sub="T") for r in ("753", "A01")]
    namseong = _cand("동작14", "후문", "남성", 28, sub="T")
    slow = _cand("5517", "봉천고개", "숭실대입구", 33, sub="T")
    got = trip.pick_candidates(same + middle + [namseong, slow])
    names = [c.legs[0].route_name for c in got]
    assert names == ["742", "752", "040", "753", "A01", "동작14"]   # 같은 길은 3개까지, 33분은 22+10분 밖


def test_pick_candidates_caps_paths_and_handles_missing_times():
    many = [_cand(str(i), f"s{i}", "t", 20 + i * 0.1) for i in range(12)]
    assert len(trip.pick_candidates(many, max_paths=8)) == 8
    no_time = [_cand("1", "a", "b", 0), _cand("2", "c", "d", 0)]
    assert len(trip.pick_candidates(no_time)) == 2              # 시간이 하나도 없으면 그대로
    assert [c.legs[0].route_name for c in trip.pick_candidates(no_time + [_cand("3", "e", "f", 30)])] == ["3"]
    assert trip.pick_candidates([]) == []


# ---------------------------------------------------------------- 마을버스 "출발대기" 어림 (2026-12-03)
from arrivals import waiting_estimate  # noqa: E402

_NOW = datetime(2026, 12, 3, 9, 40, tzinfo=KST).timestamp()


def _waiting_items(msg="출발대기", term="21", first="20261203060000", last="20261203231300"):
    """동작14 모양: 1~3번 정류소가 모두 출발대기. 3번이 내 정류소."""
    return [{"stId": f"S{n}", "staOrd": str(n), "arrmsg1": msg, "arrmsg2": msg, "vehId1": "0", "traTime1": "0",
             "term": term, "firstTm": first, "lastTm": last} for n in (1, 2, 3)]


def test_waiting_estimate_uses_headway_and_stops_from_the_start():
    w = waiting_estimate(_waiting_items(), "S3", 3, _NOW, 90.0)
    assert w.headway_sec == 21 * 60
    assert w.eta_sec == 2 * 90 + 21 * 60 / 2          # 기점에서 두 정류소 + 배차 간격의 절반


def test_waiting_estimate_none_when_service_is_over_or_not_waiting():
    assert waiting_estimate(_waiting_items(last="20261203080000"), "S3", 3, _NOW, 90.0) is None   # 막차 지남
    assert waiting_estimate(_waiting_items(msg="운행종료"), "S3", 3, _NOW, 90.0) is None
    before = waiting_estimate(_waiting_items(first="20261203100000"), "S3", 3, _NOW, 90.0)
    assert before.eta_sec == 20 * 60                                                          # 첫차 전: 첫차까지


def test_waiting_estimate_ignores_same_first_and_last_time():
    # 동작14 2번째 정류소처럼 첫차·막차가 같은 시각(17:24)이면 첫차까지 기다린다고 보지 않는다
    w = waiting_estimate(_waiting_items(first="20261203172400", last="20261203172400"), "S3", 3, _NOW, 90.0)
    assert w.eta_sec == 2 * 90 + 21 * 60 / 2


def test_waiting_estimate_counts_from_a_mid_route_turnaround():
    # 6019 모양: 1~4번은 버스가 오고 있고, 5~7번이 "회차대기". 7번이 내 정류소면 5번(회차 지점)부터 센다
    items = [{"stId": f"S{n}", "staOrd": str(n), "arrmsg1": "3분후[1번째 전]" if n < 5 else "회차대기", "vehId1": "1",
              "term": "50", "firstTm": "20261203043100", "lastTm": "20261203201200"} for n in range(1, 8)]
    w = waiting_estimate(items, "S7", 7, _NOW, 190.0)
    assert w.eta_sec == 2 * 190 + 300               # 회차 지점에서 두 정류소 + 쉬는 시간(배차 간격 절반 25분 대신 5분)


def test_plan_first_leg_estimates_a_waiting_village_bus():
    items = _waiting_items() + [{"stId": "S9", "staOrd": "9", "arrmsg1": "출발대기", "vehId1": "0", "term": "21"}]
    cand = Candidate((trip.Leg("119900012", "동작14", "S3", "후문", 37.49, 126.96, "S9", "사당중", 37.48, 126.97),), 20, 0)
    first = {"answer": "unknown", "mySec": {"walk": 120, "run": 80, "sprint": 60}}
    p = plan(cand, first, {"119900012": items}, (37.48, 126.97), _NOW)
    assert p["totalSec"] is not None and p["estimated"]
    assert p["legs"][0]["boardInSec"] == round(2 * 90 + 21 * 30)
    assert p["legs"][0]["busSource"] == "waiting" and p["unsureLegs"] == [0]


# ---------------------------------------------------------------- 직접 잇기: 버스 → 역 → 지하철 (2026-12-03)
from runornot import Stop  # noqa: E402


def _join_world():
    """7호선 숭실대입구 - 남성 - 이수 - 고속터미널. 버스 742는 정보과학관앞 → 남성역 정류소 → (돌아서) 이수역 정류소."""
    adj = {"7": {"숭실대입구": {"남성"}, "남성": {"숭실대입구", "이수"}, "이수": {"남성", "고속터미널"},
                 "고속터미널": {"이수"}}}
    net = _sd.Network(adj, {}, {("1007", "남성"): "1007000737", ("1007", "고속터미널"): "1007000734"}, {})
    coords = _sd.StationCoords({("7", "숭실대입구"): (37.4963, 126.9536), ("7", "남성"): (37.4846, 126.9711),
                                ("7", "이수"): (37.4867, 126.9821), ("7", "고속터미널"): (37.5049, 127.0049)}, {})
    stops = [Stop(1, "B1", "", "정보과학관앞", 37.4950, 126.9600, "", 0, 0),
             Stop(2, "B2", "", "남성역", 37.4848, 126.9713, "", 0, 0),
             Stop(12, "B3", "", "이수역", 37.4869, 126.9822, "", 0, 0)]
    seoul = [Candidate((trip.Leg("100100118", "742", "B1", "정보과학관앞", 37.4950, 126.9600, "X", "숭실대입구역",
                                 37.4963, 126.9536), SUB_LEG), 22, 0)]
    return net, coords, {"100100118": stops}, seoul


def test_join_bus_subway_finds_a_transfer_station_seoul_did_not_pick():
    net, coords, stops, seoul = _join_world()
    got = trip.join_bus_subway(ROUTE_742, stops, net, coords, (37.4947, 126.9603), (37.5050, 127.0050), seoul)
    assert len(got) == 1                                          # 노선·호선마다 가장 빠른 것 하나
    bus, train = got[0].legs
    assert (bus.route_name, bus.board_name, bus.alight_name) == ("742", "정보과학관앞", "남성역")
    assert (train.line, train.board_name, train.alight_name, train.hops) == ("7", "남성", "고속터미널", 2)
    assert train.board_id == "1007000737" and train.route_id == "subway:7" and got[0].api_min > 0


def test_join_bus_subway_needs_a_station_near_the_destination():
    net, coords, stops, seoul = _join_world()
    assert trip.join_bus_subway(ROUTE_742, stops, net, coords, (37.4947, 126.9603), (37.60, 127.10), seoul) == []
    assert trip.join_bus_subway(ROUTE_742, stops, None, coords, (37.4947, 126.9603), (37.5050, 127.0050), seoul) == []


ROUTE_742 = [("100100118", "742")]


def test_join_bus_subway_also_uses_nearby_routes_seoul_never_mentioned():
    net, coords, stops, _ = _join_world()
    got = trip.join_bus_subway(ROUTE_742, stops, net, coords, (37.4947, 126.9603), (37.5050, 127.0050), [])
    assert [c.legs[0].route_name for c in got] == ["742"]     # 서울시 후보가 없어도 근처 노선으로 만든다


def test_join_subway_bus_is_the_mirror_for_the_last_leg():
    # 고속터미널에서 7호선 → 남성역에서 내려 742 → 정보과학관앞. 이수역 정류소는 버스로 한참 앞이라 남성역이 빠르다
    net, coords, _, _ = _join_world()
    stops = {"100100118": [Stop(1, "B3", "", "이수역", 37.4869, 126.9822, "", 0, 0),
                           Stop(11, "B2", "", "남성역", 37.4848, 126.9713, "", 0, 0),
                           Stop(12, "B1", "", "정보과학관앞", 37.4950, 126.9600, "", 0, 0)]}
    got = trip.join_subway_bus(ROUTE_742, stops, net, coords, (37.5050, 127.0050), (37.4947, 126.9603))
    assert len(got) == 1
    train, bus = got[0].legs
    assert (train.line, train.board_name, train.alight_name, train.hops) == ("7", "고속터미널", "남성", 2)
    assert (bus.route_name, bus.board_name, bus.alight_name) == ("742", "남성역", "정보과학관앞")
    # 서울시가 이미 준 조합(742 남성역 정류소 ← 7호선 남성)은 다시 만들지 않는다
    seoul = [Candidate((train, bus), 30, 0)]
    again = trip.join_subway_bus(ROUTE_742, stops, net, coords, (37.5050, 127.0050), (37.4947, 126.9603), seoul)
    assert all((c.legs[1].board_id, c.legs[0].alight_name) != ("B2", "남성") for c in again)


def test_merge_joined_gives_joined_paths_their_own_seats():
    seoul = [_cand(str(i), f"s{i}", "t", 20 + i, sub="T") for i in range(8)]      # 서울시 길 8개가 자리를 다 채웠다
    joined = [_cand("742", "B1", "남성", 29, sub="Y"), _cand("752", "B1", "남성", 30, sub="Y"),
              _cand("9", "x", "y", 45, sub="Y")]                                    # 45분은 20 + 10분 밖
    got = trip.merge_joined(trip.pick_candidates(seoul), joined)
    names = [c.legs[0].route_name for c in got]
    assert "742" in names and "752" in names and "9" not in names
    assert [c.api_min for c in got] == sorted(c.api_min for c in got)
    assert trip.merge_joined(seoul, []) == seoul


# ---------------------------------------------------------------- 갈아탈 버스: 셋째 이후 버스 (2026-12-03)
def test_buses_behind_projects_the_third_bus_from_stops_before_mine():
    # 내 정류소(20번)에는 A(1분)·B(10분)만 나온다. C는 앞 정류소 12번에 5분, 15번에 9분으로 나온다
    etas = {"A": [(19, 0), (20, 60)], "B": [(18, 400), (20, 600)], "C": [(12, 300), (15, 540)],
            "D": [(21, 30)]}                                      # D는 이미 지나갔다
    got = trip.buses_behind(etas, 20, 90.0, {"A", "B"})
    assert [(a.veh_id, a.eta_sec) for a in got] == [("C", 540 + 5 * 90)]


def test_catch_after_uses_the_third_bus_before_guessing_by_headway():
    two = [Arrival("A", 36, None, "", False), Arrival("B", 612, None, "", False)]
    third = [Arrival("C", 990, None, "", False)]
    assert catch_after(two, 900, third) == (990, "C", True)      # 실제 차량, 시간은 이어 잡은 값
    assert catch_after(two, 100, third) == (612, "B", False)     # 두 대 안에서 타면 그대로
    t, veh, guess = catch_after(two, 1200, third)
    assert veh is None and guess and t >= 1200                   # 셋째도 놓치면 배차 간격으로


def test_plan_passes_the_walk_lines_it_was_given():
    two = Candidate((trip.Leg("1", "1", "A", "a", 37.50, 126.96, "B", "b", 37.51, 126.97),), 10, 0)
    items = [{"stId": "A", "staOrd": "1", "arrmsg1": "3분후[1번째 전]", "vehId1": "V", "traTime1": "180"},
             {"stId": "B", "staOrd": "5", "arrmsg1": "9분후[4번째 전]", "vehId1": "V", "traTime1": "540"}]
    dest = (37.515, 126.975)
    walks = {trip.seg_key(37.51, 126.97, *dest): {"sec": 100, "crossings": [], "path": [[37.51, 126.97], [37.515, 126.975]]}}
    first = {"answer": "walk", "mySec": {"walk": 60, "run": 40, "sprint": 30}}
    p = plan(two, first, {"1": items}, dest, time.time(), walks=walks)
    assert p["endPath"] == [[37.51, 126.97], [37.515, 126.975]]
    assert plan(two, first, {"1": items}, dest, time.time())["endPath"] is None


def test_station_ends_marks_which_end_of_a_walk_is_a_subway_station():
    import trip_api
    bus = trip.Leg("1", "752", "A", "a", 37.49, 126.96, "B", "남성역", 37.485, 126.971)
    train = trip.Leg("subway:7", "7호선", "1", "남성", 37.4846, 126.9711, "2", "고속터미널", 37.5049, 127.0049, "subway", "7", 2)
    c = Candidate((bus, train), 25, 0)
    dest = (37.506, 127.006)
    segs = trip.walk_segments(c, dest)
    assert [trip_api._station_ends(c, s, dest) for s in segs] == [(False, True), (True, False)]


def test_plan_marks_off_hours_and_rank_drops_it():
    # 새벽A504처럼 내 정류소가 "운행종료"면 그 경로는 지금 탈 수 없다. 다른 경로가 있으면 목록에서 뺀다
    items = [{"stId": f"S{n}", "staOrd": str(n), "arrmsg1": "운행종료", "vehId1": "0", "term": "0",
              "firstTm": "20261203033000", "lastTm": "20261203060000"} for n in (1, 2, 3)]
    cand = Candidate((trip.Leg("101000010", "새벽A504", "S1", "가", 37.49, 126.96, "S3", "나", 37.48, 126.97),), 20, 0)
    first = {"answer": "unknown", "mySec": {"walk": 120, "run": 80, "sprint": 60}}
    p = plan(cand, first, {"101000010": items}, (37.48, 126.97), _NOW)
    assert p["offHours"] and p["totalSec"] is None and "운행하지 않아요" in p["problem"]
    ok = {**p, "offHours": False, "totalSec": 900, "legs": [{**p["legs"][0], "routeName": "6515"}]}
    assert [r["legs"][0]["routeName"] for r in trip.rank([p, ok])] == ["6515"]
    assert len(trip.rank([p])) == 1                 # 다 운행하지 않으면 남긴다 (왜 없는지 보이게)


def test_access_sec_uses_the_middle_like_the_run_or_not_answer():
    # 경로 순위의 역 안 시간은 달릴지 말지 판정(subway.platform_times)과 같은 가운데 값이다 (2026-12-03, 전에는 가장 늦은 끝)
    import subway
    from trip import access_sec
    lo, hi = subway.station_access(17.0, "walk")   # 깊이를 모르는 역은 가운데 깊이(17 m)로
    assert access_sec(None, "7", "어딘가") == (lo + hi) / 2


def _line7(names):
    """동쪽으로 1 km마다 역 하나인 가짜 7호선. 역 ID는 1007000 + 순번."""
    from subway_data import Network, StationCoords
    adjacent = {n: set() for n in names}
    for a, b in zip(names, names[1:]):
        adjacent[a].add(b)
        adjacent[b].add(a)
    coords = {("7", n): (37.5, 127.0 + i * 0.0113) for i, n in enumerate(names)}
    net = Network({"7": adjacent}, {"7": list(names)}, {("1007", n): str(1007000 + i) for i, n in enumerate(names)},
                  {str(1007000 + i): n for i, n in enumerate(names)})
    from trip import SubwayCtx
    return SubwayCtx(net, StationCoords(coords, {}), [], [], {}), coords


def test_best_alight_picks_the_station_nearest_in_time_on_the_same_direction():
    # 서울시는 내릴 역을 하나만 준다(2026-12-03 숭실대 → 고속터미널: 숭실대입구에서 타면 반포).
    # 같은 노선·같은 방향의 역 가운데 "열차 + 역 안 + 곧은 거리 걷기"가 가장 작은 역에서 내리게 바꾼다.
    from trip import Leg, best_alight
    ctx, at = _line7(["서쪽", "가", "나", "다", "라"])
    def cand(board, alight):
        return Candidate((Leg("subway:7", "7호선", "1", board, *at[("7", board)], "2", alight, *at[("7", alight)],
                              "subway", "7", 1),), 20, 0)
    near_da = (37.5003, at[("7", "다")][1])           # 다역 바로 옆
    moved = best_alight(cand("가", "라"), ctx, near_da).legs[-1]
    assert (moved.alight_name, moved.alight_id, moved.hops) == ("다", "1007003", 2)
    assert moved.alight_lat == at[("7", "다")][0]
    assert best_alight(cand("가", "나"), ctx, near_da).legs[-1].alight_name == "다"   # 더 가서 내린다
    same = cand("가", "다")
    assert best_alight(same, ctx, near_da) == same                                    # 이미 가장 낫다
    # 반대 방향 역(서쪽)은 목적지 옆이어도 고르지 않는다
    near_west = (37.5003, at[("7", "서쪽")][1])
    assert best_alight(cand("가", "라"), ctx, near_west).legs[-1].alight_name == "나"
    # 버스로 끝나는 후보·노선 연결을 모를 때는 그대로
    bus = Candidate((Leg("100100117", "752", "1", "a", 37.5, 127.0, "2", "b", 37.5, 127.01),), 20, 0)
    assert best_alight(bus, ctx, near_da) == bus
    assert best_alight(same, None, near_da) == same


# ---------------------------------------------------------------- 걸어서만 가는 길 (2026-12-04)
def test_trip_to_a_near_place_gives_the_walking_route_with_its_crossings(client, monkeypatch):
    import runornot_api as ron
    from test_walkroute import ROUTE

    async def tmap_walk(client, start, end):
        return ROUTE
    monkeypatch.setattr(ron, "fetch_walk", tmap_walk)
    got = client.post("/api/trip", json={"lat": 37.49620, "lng": 126.95750, "destLat": 37.49519, "destLng": 126.95710}).json()
    walk = got["walk"]
    assert got["candidates"] == [] and walk["source"] == "tmap"
    assert walk["walkM"] == 190 and walk["crosswalkCount"] == 1
    assert len(walk["path"]) >= 2 and walk["path"][0] == [37.4962, 126.9575]
    assert walk["totalSec"] >= walk["waitSec"] >= 0 and got["walkSec"] == walk["totalSec"]


def test_walk_only_asks_the_live_signals_on_its_route(client, monkeypatch):
    # 2026-12-05: 걷기만 하는 길도 버스 답처럼 길 위 신호 교차로의 지금 신호를 받아 계산에 넣는다 (전에는 빈 값)
    import crossing_log
    import runornot_api as ron
    from signals import Intersection
    from test_walkroute import ROUTE

    async def tmap_walk(client, start, end):
        return ROUTE
    item = Intersection("9999", "가짜교차로", 37.4957, 126.9573)
    asked, seen = [], []

    async def fake_gather(c, items, received, now):
        asked.extend(i.itst_id for i in items)
        received["9999"] = (now, {"marker": True})

    real_ground = ron.ground_times

    def spy_ground(start, target, walk_json, infos, intersections, store, received, *a, **k):
        seen.append(dict(received))
        return real_ground(start, target, walk_json, infos, intersections, store, {}, *a, **k)

    async def no_refresh():
        return None
    monkeypatch.setattr(ron, "fetch_walk", tmap_walk)
    monkeypatch.setattr(ron, "signal_intersections", lambda: [item])
    monkeypatch.setattr(ron, "intersections_on_route", lambda route, inters, infos=None: list(inters))
    monkeypatch.setattr(ron, "_gather_signals", fake_gather)
    monkeypatch.setattr(ron, "ground_times", spy_ground)
    monkeypatch.setattr(crossing_log, "refresh", no_refresh)
    got = client.post("/api/trip", json={"lat": 37.49620, "lng": 126.95750, "destLat": 37.49519, "destLng": 126.95710})
    assert got.status_code == 200 and got.json()["walk"]["source"] == "tmap"
    assert asked == ["9999"] and "9999" in seen[0]


def test_trip_to_a_near_place_without_a_walking_route_guesses_from_the_distance(client):
    got = client.post("/api/trip", json={"lat": 37.4963, "lng": 126.9575, "destLat": 37.4965, "destLng": 126.9577}).json()
    assert got["walk"]["source"] == "straight" and got["walk"]["path"] == [] and got["walk"]["waitSec"] == 0


def test_trip_in_walking_range_gives_both_routes_and_the_walk(client):
    # 곧은 거리 약 1.1 km: 버스 후보도 찾고 걸어서 가는 길도 준다 (화면이 견준다)
    got = client.post("/api/trip", json={"lat": 37.4960, "lng": 126.9537, "destLat": 37.5059, "destLng": 126.9537}).json()
    assert len(got["candidates"]) == 1 and got["walk"] is not None and got["walk"]["totalSec"] > 0
    assert "walkSec" not in got


def test_trip_far_away_does_not_ask_for_a_walk(client, monkeypatch):
    import runornot_api as ron

    async def no_walk(client, start, end):
        assert end != (37.5553, 126.9729), "멀면 목적지까지 걷는 길을 받지 않는다"
        return None
    monkeypatch.setattr(ron, "fetch_walk", no_walk)
    got = client.post("/api/trip", json={"lat": 37.4960, "lng": 126.9537, "destLat": 37.5553, "destLng": 126.9729}).json()
    assert got["walk"] is None


def test_trip_still_gives_the_walk_when_route_search_is_down(client, monkeypatch):
    import trip_api

    async def down(*a, **k):
        return None
    monkeypatch.setattr(trip_api, "_seoul", down)
    got = client.post("/api/trip", json={"lat": 37.4960, "lng": 126.9537, "destLat": 37.5059, "destLng": 126.9537})
    assert got.status_code == 200 and got.json()["candidates"] == [] and got.json()["walk"] is not None


def test_frontier_asks_the_walk_near_the_stop_too(client, monkeypatch):
    # 2026-12-04 상도역: 정류소에서 150 m 안이면 걷는 길을 받지 않아(곧은 거리) 길 건너 정류소로 가는 회색 길과 횡단보도가
    # 사라졌다. 40 m 넘게 떨어져 있으면 다시 구할 때도 걷는 길을 묻는다 (받아 둔 길이 있으면 TMAP을 부르지 않는다)
    import runornot_api as ron
    cand = client.post("/api/trip", json={"lat": 37.4960, "lng": 126.9537, "destLat": 37.5553,
                                          "destLng": 126.9729}).json()["candidates"][0]
    asked = []

    async def record_walk(c, start, end):
        if (round(end[0], 4), round(end[1], 4)) == (37.4964, 126.9537):   # 탈 정류소로 가는 길만 센다
            asked.append(start)
        return None
    monkeypatch.setattr(ron, "fetch_walk", record_walk)
    body = {"destLat": 37.5553, "destLng": 126.9729, "stopId": "119000073", "candidates": [{"legs": cand["legs"]}]}
    assert client.post("/api/frontier", json={**body, "lat": 37.4973, "lng": 126.9537}).status_code == 200   # 100 m
    assert len(asked) == 1
    assert client.post("/api/frontier", json={**body, "lat": 37.49650, "lng": 126.9537}).status_code == 200  # 11 m
    assert len(asked) == 1


def test_frontier_at_the_stop_waits_for_the_bus_coming_soon():
    # 이미 정류소에 있으면(first["atStop"]) 곧 오는 버스도 "정류장에서 기다리세요" (2026-12-04 상도역)
    items = [row("119000073", 10, "A", 40, "B", 300), row("101000007", 20, "B", 1300)]
    here = {**first("walk", walk=20), "atStop": True}
    got = frontier([ONE], "119000073", here, {"100100081": items}, DEST_AT_ALIGHT, NOW)
    assert got[0]["vehId"] == "A" and got[0]["answer"] == "walk" and got[0]["headline"] == "정류장에서 기다리세요"
    away = frontier([ONE], "119000073", first("walk", walk=20), {"100100081": items}, DEST_AT_ALIGHT, NOW)
    assert away[0]["vehId"] == "A" and away[0]["answer"] != "walk"   # 정류소에 없으면 40초 버스는 뛰어야 한다


def test_paced_walk_is_the_slowest_pace_that_makes_it():
    # 2026-12-05: 뛰라는 답이면 걷기 시간(953초)이 열차 오는 시간(688초)보다 길어 시간 막대에서 기다림이 사라졌다.
    # 열차 전에 닿는 가장 느린 걸음으로 센다: 뛰면 632초에 닿아 56초 기다린다
    my = {"walk": 953, "run": 632, "sprint": 546}
    assert trip.paced_walk(my, 688) == 632
    assert trip.paced_walk(my, 1000) == 953     # 걸어도 된다
    assert trip.paced_walk(my, 600) == 546      # 전속력이면 된다
    assert trip.paced_walk(my, 300) == 546      # 다 늦으면 전속력


def test_walking_route_counts_crossings_whose_signal_is_unknown(client, monkeypatch):
    # 횡단보도 자료가 없어 신호를 모르는 건넘도 센다. 대기를 어림해 더하면서 "건너는 횡단보도 없음"이라 하지 않게 (2026-12-05)
    import runornot_api as ron
    from test_walkroute import ROUTE

    async def tmap_walk(client, start, end):
        return ROUTE
    monkeypatch.setattr(ron, "fetch_walk", tmap_walk)
    real = ron.ground_times

    def unknown_only(*a, **k):
        # 실제 화면처럼: 신호를 아는 횡단보도는 없고, 신호 모름 건넘 둘에 어림 대기를 더했다
        my, g = real(*a, **k)
        g["crosswalks"] = []
        g["crossings"] = [{"kind": "unknown", "atM": 151}, {"kind": "unknown", "atM": 204}]
        return my, g
    monkeypatch.setattr(ron, "ground_times", unknown_only)
    got = client.post("/api/trip", json={"lat": 37.49620, "lng": 126.95750, "destLat": 37.49519, "destLng": 126.95710}).json()
    assert got["walk"]["crosswalkCount"] == 2


def test_walking_route_does_not_count_road_crossings_as_crosswalks(client, monkeypatch):
    # 지도에 회색 점선으로 그리는 건넘(kind "road"·"free")은 횡단보도로 세지 않는다 (2026-12-05 숭실대 → 정보과학관:
    # 신호등 횡단보도 1곳 + 점선 1곳을 "횡단보도 2곳"이라 했다)
    import runornot_api as ron
    from test_walkroute import ROUTE

    async def tmap_walk(client, start, end):
        return ROUTE
    monkeypatch.setattr(ron, "fetch_walk", tmap_walk)
    real = ron.ground_times

    def one_and_road(*a, **k):
        my, g = real(*a, **k)
        g["crosswalks"] = []
        g["crossings"] = [{"kind": "road"}, {"kind": "free", "atM": 220}, {"kind": "signal", "atM": 256}]
        return my, g
    monkeypatch.setattr(ron, "ground_times", one_and_road)
    got = client.post("/api/trip", json={"lat": 37.49620, "lng": 126.95750, "destLat": 37.49519, "destLng": 126.95710}).json()
    assert got["walk"]["crosswalkCount"] == 1
