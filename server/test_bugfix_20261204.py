"""2026-12-04 기능별 버그 점검에서 찾아 고친 것들. 가짜 자료만 쓴다 (바깥을 부르지 않는다)."""
import time
from datetime import datetime

import arrivals
import signal_clock
import subway
import trip
from subway_data import Network

# 5호선 갈래길 장난감: 광나루 - 천호 - 강동 ┬ 길동 - 굽은다리 - 하남검단산
#                                          └ 둔촌동 - 올림픽공원 - 마천
_EDGES = [("광나루", "천호"), ("천호", "강동"), ("강동", "길동"), ("길동", "굽은다리"), ("굽은다리", "하남검단산"),
          ("강동", "둔촌동"), ("둔촌동", "올림픽공원"), ("올림픽공원", "마천")]


def _net() -> Network:
    adj: dict[str, set[str]] = {}
    for a, b in _EDGES:
        adj.setdefault(a, set()).add(b)
        adj.setdefault(b, set()).add(a)
    return Network({"5": adj}, {"5": sorted(adj)}, {}, {}, {})


def _train(no: str, dest: str, eta: float, toward: str = "강동") -> subway.TrainArrival:
    return subway.TrainArrival(no, "1005", "하행", f"{dest}행 - {toward}방면", dest, eta, eta + 60, "99", "", False, False,
                               "", "", f"{toward} 방면", "")


def test_branch_train_not_chosen_for_other_branch():
    """천호 → 둔촌동: 먼저 오는 하남검단산행은 둔촌동에 안 간다. 마천행만 남아야 한다."""
    ctx = trip.SubwayCtx(_net(), None, [], [], {"천호": [_train("5001", "하남검단산", 60), _train("5003", "마천", 400)]})
    leg = trip.Leg("subway:5", "5호선", "x", "천호", 0, 0, "y", "둔촌동", 0, 0, "subway", "5", 2)
    _, nxt, trains = trip.subway_direction(ctx, leg)
    assert nxt == "강동"
    assert [t.train_no for t in trains] == ["5003"]


def test_short_turn_train_kept_when_it_reaches_alight():
    """강동행은 강동에서 내리는 사람에게는 탈 열차다 (종착역 = 내릴 역)."""
    ctx = trip.SubwayCtx(_net(), None, [], [], {"광나루": [_train("5100", "강동", 60, "천호")]})
    leg = trip.Leg("subway:5", "5호선", "x", "광나루", 0, 0, "y", "강동", 0, 0, "subway", "5", 2)
    _, _, trains = trip.subway_direction(ctx, leg)
    assert [t.train_no for t in trains] == ["5100"]


def test_position_estimate_skips_train_ending_before_station():
    """광나루에서 강동행으로 가는 열차는 길동에 오지 않는다."""
    p = subway.TrainPosition("5888", "1005", "", "광나루", "1", "2", "강동", False, False, 0.0, 0, 0, None,
                             next_name="천호")
    assert subway.arrivals_from_positions(_net(), "5", "길동", [p], []) == []


def test_passed_bus_is_dropped():
    """60초 전에 "40초 뒤"였던 버스는 지나갔다. 두 번째 버스가 이번 버스가 된다."""
    now = time.time()
    made = datetime.fromtimestamp(now - 60, arrivals.KST).strftime("%Y-%m-%d %H:%M:%S.0")
    item = {"mkTm": made, "arrmsg1": "1분후[1번째 전]", "vehId1": "111", "traTime1": "40",
            "arrmsg2": "5분후[4번째 전]", "vehId2": "222", "traTime2": "300"}
    got = arrivals.parse_arrivals(item, now)
    assert [a.veh_id for a in got] == ["222"]
    assert abs(got[0].eta_sec - 240) < 2


def test_bus_just_due_kept_at_zero():
    """조금(15초 안) 지난 버스는 정류소에 서 있는 중일 수 있어 0초로 남긴다."""
    now = time.time()
    made = datetime.fromtimestamp(now - 50, arrivals.KST).strftime("%Y-%m-%d %H:%M:%S.0")
    item = {"mkTm": made, "arrmsg1": "곧 도착", "vehId1": "111", "traTime1": "40"}
    got = arrivals.parse_arrivals(item, now)
    assert [a.veh_id for a in got] == ["111"] and got[0].eta_sec == 0


def test_stopped_plan_keeps_later_legs():
    """첫 구간에서 계산을 멈춰도 갈아탈 구간이 남아야 한다 (742 → 360이 742 직행처럼 보이던 것)."""
    a = trip.Leg("100100001", "742", "S1", "가", 37.5, 127.0, "S2", "나", 37.51, 127.01)
    b = trip.Leg("100100002", "360", "S2", "나", 37.51, 127.01, "S3", "다", 37.52, 127.02)
    cand = trip.Candidate((a, b), 30, 5000)
    got = trip.plan(cand, None, {}, (37.53, 127.03), time.time())
    assert got["totalSec"] is None
    assert [leg["routeName"] for leg in got["legs"]] == ["742", "360"]
    assert got["legs"][1]["boardInSec"] is None


class _State:
    def __init__(self, green: bool, remain_sec: float):
        self.green, self.remain_sec = green, remain_sec


class _Clock:
    """방향 이름마다 정한 신호를 주는 가짜 시계. at이 바뀌면 남은 초만큼 지나 반대 신호가 된다."""
    def __init__(self, states: dict, cycle_red: float = 100.0):
        self.states, self.cycle_red = states, cycle_red

    def signals(self, name):
        return [code + "Pdsg" for code in self.states]

    def state(self, name, signal, at):
        green, remain = self.states[signal[: -len("Pdsg")]]
        if at > 1000.0:   # 지금 신호가 끝난 뒤
            return _State(not green, self.cycle_red)
        return _State(green, remain)


class _Item:
    name, itst_id, lat, lng = "교차로", "1", 37.5, 127.0


def _patch(monkeypatch, clock, names_by_dir):
    import signals
    monkeypatch.setattr(signal_clock, "_signals", None)   # 끝나면 원래 것으로 돌아간다
    monkeypatch.setattr(signal_clock, "_load", lambda: clock)
    monkeypatch.setattr(signal_clock, "_load_history", lambda: None)   # 경찰청 시계(가짜)만 쓴다
    monkeypatch.setattr(signals, "nearest_intersection", lambda *a, **k: _Item())
    monkeypatch.setattr(signals, "names_for_crossing", lambda codes, lat, lng, path: names_by_dir[path[0][0] < path[-1][0]])


_NORTH = [(37.4999, 127.0), (37.5001, 127.0)]   # 약 22 m를 북쪽으로
_SOUTH = list(reversed(_NORTH))


def test_signal_two_names_disagree_returns_unknown(monkeypatch):
    """교차로 한가운데 횡단보도: 두 방향 이름의 신호가 다르면 고르지 않는다 (실시간 쪽 pick_for_crossing과 같게)."""
    _patch(monkeypatch, _Clock({"nt": (True, 30.0), "st": (False, 50.0)}), {True: ["nt", "st"], False: ["st", "nt"]})
    assert signal_clock.crossing_wait([])(37.5, 127.0, _NORTH, 1000.0) is None


def test_signal_name_not_reused_for_opposite_direction(monkeypatch):
    """같은 자리를 북쪽으로 건넌 뒤 남쪽으로 건너도 남쪽 이름의 신호를 본다."""
    _patch(monkeypatch, _Clock({"nt": (True, 30.0), "st": (False, 50.0)}), {True: ["nt"], False: ["st"]})
    wait = signal_clock.crossing_wait([])
    assert wait(37.5, 127.0, _NORTH, 1000.0) == 0.0
    assert wait(37.5, 127.0, _SOUTH, 1000.0) == 50.0


def test_signal_green_too_short_to_cross_waits_next_green(monkeypatch):
    """초록이 0.3초 남았을 때 닿으면 22 m를 못 건넌다 → 빨강이 끝날 때까지 기다린다."""
    _patch(monkeypatch, _Clock({"nt": (True, 0.3)}, cycle_red=100.0), {True: ["nt"], False: ["nt"]})
    assert signal_clock.crossing_wait([])(37.5, 127.0, _NORTH, 1000.0) == 0.3 + 0.5 + 100.0


class _Z(dict):
    """np.load 결과처럼 files를 가진 사전 (osmwalk.Graph가 읽는 모양)."""
    @property
    def files(self):
        return list(self.keys())


def _toy_graph(main_n: int):
    """동서로 긴 본 도로(main_n개 점, 약 10 m 간격)와, 출발점 바로 옆의 끊긴 두 점짜리 조각."""
    import numpy as np
    import osmwalk
    lat0, lng0 = 37.5, 127.0
    lats = [lat0] * main_n + [lat0 + 0.00003, lat0 + 0.00003]          # 섬: 본 도로에서 약 3 m 북쪽
    lngs = [lng0 + i * 0.0001 for i in range(main_n)] + [lng0 - 0.00005, lng0 + 0.00005]
    adj = {i: [] for i in range(main_n + 2)}
    for i in range(main_n - 1):
        adj[i].append(i + 1)
        adj[i + 1].append(i)
    adj[main_n].append(main_n + 1)
    adj[main_n + 1].append(main_n)
    indptr, nbr = [0], []
    for i in range(main_n + 2):
        nbr += adj[i]
        indptr.append(len(nbr))
    m = len(nbr)
    z = _Z(lat=np.array([round(x * 1e6) for x in lats], dtype=np.int64), lng=np.array([round(x * 1e6) for x in lngs], dtype=np.int64),
           indptr=np.array(indptr, dtype=np.int64), nbr=np.array(nbr, dtype=np.int64),
           length=np.full(m, 9.0, dtype=np.float32), kind=np.full(m, 11, dtype=np.uint8), road=np.zeros(m, dtype=np.uint8),
           node_flag=np.zeros(main_n + 2, dtype=np.uint8), built=np.array(["toy"]))
    return osmwalk.Graph(z)


def test_osm_walk_snaps_off_small_island(monkeypatch):
    """출발점이 본 도로망과 끊긴 작은 조각에 더 가까워도, 본 도로에 다시 붙여 길을 찾는다 (숭실대 앞 200 m가 None이던 것)."""
    import osmwalk
    g = _toy_graph(osmwalk.ISLAND_MAX + 100)
    monkeypatch.setattr(osmwalk, "_g", g)
    start, end = (37.50003, 127.0), (37.5, 127.0 + 0.0001 * 50)
    assert g.snap(*start)[1] >= osmwalk.ISLAND_MAX + 100       # 가장 가까운 선은 섬에 있다
    got = osmwalk.walk(start, end)
    assert got is not None
    assert 400 < got["properties"]["totalDistance"] < 500


def test_osm_walk_inside_one_island_stays(monkeypatch):
    """출발·도착이 같은 조각 안이면 그 안에서 간다."""
    import osmwalk
    g = _toy_graph(osmwalk.ISLAND_MAX + 100)
    monkeypatch.setattr(osmwalk, "_g", g)
    got = osmwalk.walk((37.50003, 126.99995), (37.50003, 127.00005))
    assert got is not None and got["properties"]["totalDistance"] < 20


# ---------------------------------------------------------------- API 점검 (2026-12-04 밤)
def test_usable_signal_does_not_call_again_when_first_fetch_failed(monkeypatch):
    """T Data가 멈췄을 때(None) 2.5초 기다려 또 부르지 않는다. 받긴 했는데 못 쓰는 값일 때만 다시 받는다."""
    import asyncio
    import runornot_api
    calls = []

    async def down(client, itst_id, fresh=False):
        calls.append(fresh)
        return None

    monkeypatch.setattr(runornot_api, "fetch_signal", down)
    monkeypatch.setattr(runornot_api, "SIGNAL_RETRY_WAIT_SEC", 0)
    assert asyncio.run(runornot_api.usable_signal(None, "2589")) is None
    assert calls == [False]


def test_fetch_walk_skips_tmap_for_a_while_after_it_failed(monkeypatch):
    """TMAP이 한 번 실패하면 FAILED_TTL_SEC 동안은 부르지 않고 바로 직접 계산한다."""
    import asyncio
    import runornot_api
    tmap, osm = [], []

    async def fail(client, kind, method, url, **kw):
        tmap.append(1)
        return None

    async def osm_walk(start, end):
        osm.append(1)
        return {"type": "FeatureCollection", "features": [], "properties": {"source": "osm"}}

    monkeypatch.setenv("TMAP_APP_KEY", "test")
    monkeypatch.setattr(runornot_api, "_json", fail)
    monkeypatch.setattr(runornot_api, "osm_walk", osm_walk)
    monkeypatch.setattr(runornot_api, "_walks", {})
    monkeypatch.setattr(runornot_api, "_tmap_down_until", 0.0)
    for _ in range(3):
        asyncio.run(runornot_api.fetch_walk(None, (37.5, 127.0), (37.501, 127.0)))
    assert tmap == [1] and len(osm) == 3


def test_seoul_items_logs_error_code_but_not_empty_result(caplog):
    """키 만료·한도 같은 오류 코드는 경고로 남긴다. 4(결과 없음)는 흔해서 남기지 않는다."""
    import logging
    import runornot_api
    with caplog.at_level(logging.WARNING, logger="run-or-not"):
        assert runornot_api._seoul_items({"msgHeader": {"headerCd": "7", "headerMsg": "인증 실패"}}) is None
        assert runornot_api._seoul_items({"msgHeader": {"headerCd": "4", "headerMsg": "결과 없음"}}) is None
    assert [r.getMessage() for r in caplog.records] == ["서울시 버스 API headerCd=7 인증 실패"]
    ok = {"msgHeader": {"headerCd": "0"}, "msgBody": {"itemList": {"a": 1}}}
    assert runornot_api._seoul_items(ok) == [{"a": 1}]


def test_subway_failure_is_remembered_only_briefly(monkeypatch):
    """지하철 위치를 받다 실패한 빈 답은 FAILED_TTL_SEC만 기억한다 (30초 내내 '열차 없음'이던 것)."""
    import asyncio
    import runornot_api
    import subway_api
    kept = []

    async def fail(client, path):
        return None

    class _D:
        net, stations, coords = _net(), {}, {}

    monkeypatch.setenv("SEOUL_SUBWAY_KEY", "test")
    monkeypatch.delenv("SUBWAY_FAKE", raising=False)
    monkeypatch.setattr(subway_api, "data", lambda: _D())
    monkeypatch.setattr(subway_api, "_call", fail)
    monkeypatch.setattr(runornot_api, "_cache", {})
    monkeypatch.setattr(runornot_api, "_remember", lambda kind, key, value, ttl: kept.append((kind, ttl)))
    asyncio.run(subway_api.fetch_positions(None, "5호선"))
    assert ("subway-pos", runornot_api.FAILED_TTL_SEC) in kept


# ---------------------------------------------------------------- trip_api (2026-12-04 예약 고침 C1~C4)
def test_stinfo_asks_once_for_same_stop_and_remembers_failure(monkeypatch):
    """같은 정류소를 동시에 물으면 한 번만 부르고, 실패는 FAILED_TTL_SEC 동안 다시 부르지 않는다."""
    import asyncio
    import runornot_api
    import trip_api
    calls = []

    async def down(client, kind, method, url, **kw):
        calls.append(kw["params"]["arsId"])
        await asyncio.sleep(0)
        return None

    monkeypatch.setenv("SEOUL_BUS_KEY", "k")
    monkeypatch.setattr(runornot_api, "_json", down)
    monkeypatch.setattr(runornot_api, "_cache", {})
    monkeypatch.setattr(runornot_api, "_locks", {})

    async def go():
        ask = lambda: trip_api._stinfo(None, "getRouteByStation", {"arsId": "20001"}, ("routes", "20001"))
        a, b = await asyncio.gather(ask(), ask())
        c = await ask()
        return a, b, c

    assert asyncio.run(go()) == (None, None, None)
    assert calls == ["20001"]


def test_stinfo_no_result_is_an_empty_list_not_a_failure(monkeypatch):
    import asyncio
    import runornot_api
    import trip_api

    async def none_here(client, kind, method, url, **kw):
        return {"msgHeader": {"headerCd": "4", "headerMsg": "결과가 없습니다."}}

    monkeypatch.setenv("SEOUL_BUS_KEY", "k")
    monkeypatch.setattr(runornot_api, "_json", none_here)
    monkeypatch.setattr(runornot_api, "_cache", {})
    monkeypatch.setattr(runornot_api, "_locks", {})
    assert asyncio.run(trip_api._stinfo(None, "getStationByPos", {}, ("pos", 37.5, 127.0))) == []


def test_seoul_key_is_unquoted(monkeypatch):
    import trip_api
    monkeypatch.setenv("SEOUL_BUS_KEY", "ab%2Bcd%3D%3D")
    assert trip_api._seoul_key() == "ab+cd=="


def test_near_stop_with_odd_distance_goes_last():
    import trip_api
    stops = [{"arsId": "1", "dist": "abc"}, {"arsId": "2", "dist": "0"}, {"arsId": "3", "dist": None}, {"arsId": "4", "dist": 35}]
    assert [s["arsId"] for s in sorted(stops, key=trip_api._dist)] == ["2", "4", "1", "3"]


def test_empty_place_search_is_remembered_briefly(monkeypatch):
    """TMAP·서울시가 잠깐 실패해 빈 답이 되어도 6시간 내내 '없음'이 되지 않는다."""
    import asyncio
    import runornot_api
    import trip_api
    kept = []

    async def nothing(client, word):
        return []

    monkeypatch.setattr(trip_api, "_tmap_places", nothing)
    monkeypatch.setattr(trip_api, "_seoul_places", nothing)
    monkeypatch.setattr(runornot_api, "_cache", {})
    monkeypatch.setattr(runornot_api, "_remember", lambda kind, key, value, ttl: kept.append(ttl))
    assert asyncio.run(trip_api.places(q="없는곳")) == {"places": []}
    assert kept == [trip_api.EMPTY_PLACE_TTL_SEC]


# ---------------------------------------------------------------- 횡단보도 자료 (2026-12-04 밤: 버튼식 신호기·건널 수 있는 초록)
def test_guess_wait_counts_only_green_long_enough_to_cross(monkeypatch):
    """신호를 모를 때의 어림도 실시간과 같은 규칙: 남은 초록이 건너는 시간보다 짧으면 다음 초록까지 기다린다."""
    import signal_wait
    from build_signal_wait import expected_wait
    model = {"cits": {"9": [[150.0, 40.0]] * 24}, "lengthEdges": [10.0], "lengthWaits": [30.0, 40.0]}
    monkeypatch.setattr(signal_wait, "_load", lambda: model)
    assert signal_wait.guess_wait("9", 0.0, at=0) == expected_wait(150.0, 40.0)        # 길이를 모르면 초록 전체
    got = signal_wait.guess_wait("9", 22.0, at=0)                                        # 22 m는 뛰어서 10초
    assert got == expected_wait(150.0, 30.0) and got > expected_wait(150.0, 40.0)
    assert signal_wait.usable_green(5.0, 30.0) == 0.0                                    # 초록보다 긴 건너기는 0


def test_push_button_crossing_is_marked():
    """버튼식 횡단보도(보행자작동신호기) 둘레를 지나면 표시에 button이 켜진다."""
    import walkroute
    from crosswalks import CrosswalkInfo
    crossing = walkroute.Crossing(at_m=10.0, length_m=12.0, path=[(37.5, 127.0), (37.5001, 127.0)])
    button = CrosswalkInfo("b", "", 37.50005, 127.0, 12.0, True, None, None, push_button=True)
    plain = button._replace(push_button=False)
    assert walkroute.push_button_near(crossing, [button])
    assert not walkroute.push_button_near(crossing, [plain])
    assert walkroute.crossing_mark(crossing, "unknown", button=True)["button"] is True


def test_build_marks_the_nearest_crosswalk_of_each_button():
    import build_crosswalks
    rows = [{"위도": "37.5", "경도": "127.0", "보행자작동신호기유무": ""},
            {"위도": "37.50008", "경도": "127.0", "보행자작동신호기유무": ""},   # 9 m
            {"위도": "37.6", "경도": "127.0", "보행자작동신호기유무": ""}]
    assert build_crosswalks.mark_buttons(rows, [(37.50001, 127.0), (37.7, 127.0)]) == 1
    assert [r["보행자작동신호기유무"] for r in rows] == ["Y", "", ""]


# ---------------------------------------------------------------- 보행등 추정 (2026-12-04: 횡단보도 면 양 끝의 보행등)
def _rect(cx, cy, length, width):
    """X 방향으로 length, Y 방향으로 width인 사각형 테두리 (닫힌 고리)."""
    h, w = length / 2, width / 2
    return [(cx - h, cy - w), (cx + h, cy - w), (cx + h, cy + w), (cx - h, cy + w), (cx - h, cy - w)]


def test_polygon_ends_are_the_two_ends_of_the_long_side():
    import build_crosswalks
    center, a, b = build_crosswalks.polygon_ends(_rect(1000.0, 2000.0, 20.0, 4.0))
    assert abs(center[0] - 1000.0) < 1e-6 and abs(center[1] - 2000.0) < 1e-6
    assert sorted(round(p[0], 6) for p in (a, b)) == [990.0, 1010.0]
    assert all(abs(p[1] - 2000.0) < 1e-6 for p in (a, b))


def test_read_polygons_reads_a_shapefile(tmp_path):
    import struct
    import build_crosswalks
    ring = _rect(200000.0, 550000.0, 20.0, 4.0)
    body = struct.pack("<i4dii", 5, 0, 0, 0, 0, 1, len(ring)) + struct.pack("<i", 0)
    body += b"".join(struct.pack("<dd", *p) for p in ring)
    data = b"\0" * 100 + struct.pack(">ii", 1, len(body) // 2) + body
    path = tmp_path / "a.shp"
    path.write_bytes(data)
    assert build_crosswalks.read_polygons(str(path)) == [ring]


def test_build_marks_no_signal_crosswalk_with_poles_at_both_ends():
    import build_crosswalks
    ring = _rect(200000.0, 550000.0, 20.0, 4.0)
    lat, lng = build_crosswalks.tm5186_to_wgs84(200000.0, 550000.0)
    def rows(label):
        return [{"위도": f"{lat:.7f}", "경도": f"{lng:.7f}", "보행자신호등유무": label, "보행등추정": ""}]
    both = [(199989.0, 550000.0), (200011.0, 550001.0)]          # 양 끝에서 1 m 남짓
    got = rows("N")
    assert build_crosswalks.mark_pole_ends(got, both, [ring]) == 1 and got[0]["보행등추정"] == "Y"
    one = rows("N")                                                # 한쪽 끝에만
    assert build_crosswalks.mark_pole_ends(one, both[:1], [ring]) == 0 and one[0]["보행등추정"] == ""
    far = rows("N")                                                # 끝에서 15 m
    assert build_crosswalks.mark_pole_ends(far, [(199975.0, 550000.0), (200025.0, 550000.0)], [ring]) == 0
    signal = rows("Y")                                             # 이미 "있음"이면 달지 않는다
    assert build_crosswalks.mark_pole_ends(signal, both, [ring]) == 0


def test_no_signal_crosswalk_with_poles_is_unknown_not_free():
    """"보행등 없음" 줄만 가까이 있어도, 그 줄에 보행등추정이 있으면 0초(free)가 아니라 모름으로 센다."""
    import walkroute
    from crosswalks import CrosswalkInfo, load_crosswalks
    crossing = walkroute.Crossing(at_m=10.0, length_m=12.0, path=[(37.5, 127.0), (37.5001, 127.0)])
    plain = CrosswalkInfo("n", "", 37.50005, 127.0, 12.0, False, None, None)
    poled = plain._replace(pole_ends=True)
    assert walkroute.unsignalized(crossing, [plain])
    assert not walkroute.unsignalized(crossing, [poled])
    route = walkroute.WalkRoute(total_m=100.0, flat_m=100.0, crossings=(crossing,))
    assert walkroute.crosswalks_on_route(route, [plain]) == ([], 0)
    assert walkroute.crosswalks_on_route(route, [poled]) == ([], 1)


def test_load_crosswalks_reads_pole_ends(tmp_path):
    from crosswalks import load_crosswalks
    path = tmp_path / "c.csv"
    path.write_text("위도,경도,보행자신호등유무,녹색신호시간,적색신호시간,보행등추정\n37.5,127.0,N,,,Y\n37.6,127.0,N,,,\n",
                    encoding="utf-8")
    assert [i.pole_ends for i in load_crosswalks(str(path))] == [True, False]
