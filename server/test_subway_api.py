"""지하철 주소(subway_api)의 계산 부분. 2026-12-02 화면 점검에서 고친 것들."""

import asyncio
from types import SimpleNamespace

import subway
import subway_api
import subway_data as sd
import trip


def test_ride_progress_without_train_counts_from_boarding(monkeypatch):
    # 탄 열차를 위치 응답에서 못 찾으면, 탄 뒤 지난 시간으로 역마다 남은 초를 어림한다 (전에는 "-"만 나왔다)
    monkeypatch.setattr(sd, "segment_sec", lambda net, line, a, b: 120.0)
    path = ["숭실대입구", "남성", "이수"]
    assert subway_api.ride_progress(None, "7", path, None, None) == [
        {"name": "남성", "etaSec": None, "estimated": True}, {"name": "이수", "etaSec": None, "estimated": True}]
    got = subway_api.ride_progress(None, "7", path, "어딘가", None, since_board=150)
    assert [g["etaSec"] for g in got] == [0, 90]          # 지난 역은 0에서 멈춘다


def test_ride_progress_with_train_ignores_since_board(monkeypatch):
    monkeypatch.setattr(sd, "segment_sec", lambda net, line, a, b: 120.0)
    got = subway_api.ride_progress(None, "7", ["숭실대입구", "남성", "이수"], "남성", "1", since_board=999)
    assert [g["etaSec"] for g in got] == [120]


def _leg():
    return trip.Leg("subway:3", "3호선", "0339", "고속터미널", 37.5, 127.0, "0340", "교대", 37.49, 127.01, "subway", "3", 1)


def _patch_transfer(monkeypatch, transfer):
    monkeypatch.setattr(subway_api, "data", lambda: SimpleNamespace(net=None, coords=None, depths=[], transfers=[transfer] if transfer else []))
    seen = {}

    def direction(ctx, leg):
        return None, None, ctx.trains[sd.normalize(leg.board_name)]

    def build(my, trains, ground, station, access):
        seen.update(my=my, ground=ground)
        return {"answer": "ok"}

    monkeypatch.setattr(trip, "subway_direction", direction)
    monkeypatch.setattr(subway, "build_answer", build)
    return seen


def test_same_station_transfer_uses_transfer_distance_not_street(monkeypatch):
    # 고속터미널 7호선 → 3호선: 역을 나갔다 들어오는 시간 대신 환승 거리로 센다
    seen = _patch_transfer(monkeypatch, sd.Transfer("7", "고속터미널", "3호선", 240.0, 240.0))

    async def no_walk(*a, **k):
        raise AssertionError("같은 역 환승에서 걷는 길을 부르면 안 된다")

    monkeypatch.setattr(subway_api.ron, "fetch_walk", no_walk)
    got = asyncio.run(subway_api.answer_for(None, _leg(), (37.5, 127.0), 0.0, exit_sec=60, trains=[],
                                            from_line="7", from_station="고속터미널"))
    assert got == {"answer": "ok"}
    assert seen["my"]["walk"] == 60 + subway.transfer_sec(240.0, "walk")
    assert seen["my"]["sprint"] == seen["my"]["run"] == 60 + subway.transfer_sec(240.0, "run")
    assert seen["ground"]["walkSource"] == "transfer" and seen["ground"]["walkM"] == 240


def test_same_station_transfer_without_distance_uses_default(monkeypatch):
    seen = _patch_transfer(monkeypatch, None)
    asyncio.run(subway_api.transfer_answer(None, _leg(), 0.0, 0.0, [], "7"))
    assert seen["my"]["walk"] == trip.SUBWAY_TRANSFER_SEC
    assert seen["my"]["run"] == trip.SUBWAY_TRANSFER_SEC * 0.6


def test_line_segments_draws_each_neighbor_pair_once():
    # 가-나-다 + 나-라 갈래. 좌표 모르는 라는 빠진다
    net = SimpleNamespace(adjacent={"7": {"가": {"나"}, "나": {"가", "다", "라"}, "다": {"나"}, "라": {"나"}}})
    where = {"가": (37.0, 127.0), "나": (37.1, 127.0), "다": (37.2, 127.0)}
    coords = SimpleNamespace(find=lambda line, name: where.get(name))
    got = subway_api.line_segments(net, coords, "7")
    assert sorted(got) == [[[37.0, 127.0], [37.1, 127.0]], [[37.1, 127.0], [37.2, 127.0]]]
    assert subway_api.line_segments(net, coords, "9") == []


def test_approach_points_follow_the_line_in_order(monkeypatch):
    monkeypatch.setattr(subway_api.subway, "line_path", lambda net, line, a, b: ["가", "나", "다"])
    where = {"가": (37.0, 127.0), "나": (37.1, 127.0), "다": (37.2, 127.0)}
    coords = SimpleNamespace(find=lambda line, name: where.get(name))
    assert subway_api.approach_points(None, coords, "7", "가", "다") == [[37.0, 127.0], [37.1, 127.0], [37.2, 127.0]]
    monkeypatch.setattr(subway_api.subway, "line_path", lambda net, line, a, b: None)
    assert subway_api.approach_points(None, coords, "7", "가", "없음") == []


# ---------------------------------------------------------------- 지하철 실시간 API 아끼기 (하루 1,000번)
def _quiet_subway(monkeypatch, answer):
    calls = []

    async def fake_json(client, kind, method, url, **kw):
        calls.append(url.rsplit("/", 1)[-1])
        return answer(url)

    monkeypatch.setenv("SEOUL_SUBWAY_KEY", "test")
    monkeypatch.delenv("SUBWAY_FAKE", raising=False)
    monkeypatch.setattr(subway_api.ron, "_json", fake_json)
    monkeypatch.setattr(subway_api.ron, "_cache", {})
    monkeypatch.setattr(subway_api, "data", lambda: None)
    monkeypatch.setattr(subway_api, "_quota_until", 0.0)
    monkeypatch.setattr(subway_api, "_good_names", {})
    return calls


def test_quota_answer_stops_calls_until_midnight(monkeypatch):
    calls = _quiet_subway(monkeypatch, lambda url: {"errorMessage": {"status": 500, "code": "ERROR-337",
                                                                      "message": "일일 호출건수 최대 1000건"}})
    assert asyncio.run(subway_api.fetch_station_trains(None, "7", "숭실대입구")) == []
    assert subway_api.quota_out() and len(calls) == 1          # 다른 이름 후보도 부르지 않는다
    asyncio.run(subway_api.fetch_station_trains(None, "7", "숭실대입구"))
    assert len(calls) == 1                                     # 자정까지 더 부르지 않는다
    left = subway_api._quota_until - subway_api.time.time()
    assert 0 < left <= 24 * 3600


def test_station_name_that_answered_is_remembered(monkeypatch):
    calls = _quiet_subway(monkeypatch, lambda url: {"realtimeArrivalList": [{}]} if url.endswith("%EC%97%AD") else {})
    monkeypatch.setattr(subway_api, "_api_names", lambda line, name: ["숭실대입구(살피재)", "숭실대입구역"])
    asyncio.run(subway_api.fetch_station_trains(None, "7", "숭실대입구"))
    assert len(calls) == 2                                     # 처음에는 첫 후보가 헛돌았다
    asyncio.run(subway_api.fetch_station_trains(None, "7", "숭실대입구"))
    assert len(calls) == 2                                     # 60초 안에는 기억한 것을 쓴다
    subway_api.ron._cache.clear()
    asyncio.run(subway_api.fetch_station_trains(None, "7", "숭실대입구"))
    assert len(calls) == 3 and calls[-1].endswith("%EC%97%AD")  # 답한 이름만 부른다


def test_station_walk_picks_the_exit_with_the_shortest_walk(monkeypatch):
    # 2026-12-05 숭실대입구: 역 가운데로 받은 길은 사당로로 내려가 1번 출구(637 m)로 갔는데, 3번 출구는 학교를 지나 515 m.
    # 출구마다 우리 도로망으로 길을 구해 땅 위 + 역 안(출구 ↔ 가운데)이 가장 짧은 출구를 쓴다
    station = (37.496258, 126.953649)
    e1, e3 = sd.Exit(37.4951391, 126.9544107, "1"), sd.Exit(37.4959585, 126.9541188, "3")
    lengths = {e1: 608.0, e3: 515.0}

    def walk_of(m):
        return {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {
            "type": "LineString", "coordinates": [[126.9585, 37.4963], [126.954, 37.496]]},
            "properties": {"index": 0, "distance": m, "facilityType": "11"}}]}

    async def osm(start, end):
        return walk_of(next(m for e, m in lengths.items() if (e.lat, e.lng) == end))

    async def no_fetch(*a, **k):
        raise AssertionError("역 가운데로 길을 받지 않는다")

    monkeypatch.setattr(subway_api, "data", lambda: SimpleNamespace(exits=[e1, e3]))
    monkeypatch.setattr(subway_api.ron, "WALK_FIRST", "osm")
    monkeypatch.setattr(subway_api.ron, "osm_walk", osm)
    monkeypatch.setattr(subway_api.ron, "fetch_walk", no_fetch)
    walk, gate = asyncio.run(subway_api.station_walk(None, (37.4963, 126.9585), station))
    assert gate == e3 and walk["features"][0]["properties"]["distance"] == 515.0


def test_inside_sec_is_taken_off_platform_time(monkeypatch):
    # 역에 닿은 뒤 지난 시간만큼 승강장까지 남은 시간이 준다. 0 밑으로는 내려가지 않는다 (2026-12-05 숭실대입구)
    seen = _patch_transfer(monkeypatch, None)

    async def walk(client, start, station):
        return None, None

    monkeypatch.setattr(subway_api, "station_walk", walk)
    monkeypatch.setattr(subway_api.ron, "crosswalks_near", lambda *a: [])
    monkeypatch.setattr(subway_api.ron, "ground_times", lambda *a, **k: ({"walk": 60, "run": 30, "sprint": 20}, {}))
    monkeypatch.setattr(subway_api, "access_ranges", lambda line, name: {})
    monkeypatch.setattr(subway, "platform_times", lambda ground, access: {"walk": 560.0, "run": 315.0, "sprint": 300.0})
    leg = _leg()
    start = (leg.board_lat, leg.board_lng)
    asyncio.run(subway_api.answer_for(None, leg, start, 0.0, trains=[]))
    assert seen["my"] == {"walk": 560.0, "run": 315.0, "sprint": 300.0}
    asyncio.run(subway_api.answer_for(None, leg, start, 0.0, trains=[], inside_sec=310))
    assert seen["my"] == {"walk": 250.0, "run": 5.0, "sprint": 0.0}


def test_subway_ride_hides_train_not_yet_at_board_station(monkeypatch):
    # 탄 열차라고 본 것이 아직 탄 역 앞(신대방삼거리)에 있으면 그 자리는 알리지 않고 탄 때부터 어림한다 (2026-12-05)
    monkeypatch.setattr(subway_api, "data", lambda: SimpleNamespace(net=None))
    monkeypatch.setattr(subway, "line_path", lambda net, line, a, b: ["숭실대입구", "남성", "이수"])
    monkeypatch.setattr(subway_api.sd, "segment_sec", lambda net, line, x, y: 120.0)

    def positions(station):
        async def fetch(client, line):
            return [SimpleNamespace(train_no="7166", station_name=station, status="1")]
        return fetch

    monkeypatch.setattr(subway_api, "fetch_positions", positions("신대방삼거리"))
    got = asyncio.run(subway_api.subway_ride("7", "7166", "숭실대입구", "이수", 30.0))
    assert got["trainAt"] is None
    assert [s["etaSec"] for s in got["stops"]] == [90, 210]
    monkeypatch.setattr(subway_api, "fetch_positions", positions("남성"))
    got = asyncio.run(subway_api.subway_ride("7", "7166", "숭실대입구", "이수", 30.0))
    assert got["trainAt"] == "남성"
