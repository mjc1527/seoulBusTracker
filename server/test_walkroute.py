import pytest

from crosswalks import CrosswalkInfo
from runornot import Signal, time_to_stop
from walkroute import (
    SLOW_FACTOR,
    Crossing,
    crosswalks_on_route,
    match_crossing,
    parse_tmap_route,
    realtime_targets,
)


def point(index, lat, lng, turn_type=11, facility="11"):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lng, lat]},
            "properties": {"index": index, "turnType": turn_type, "facilityType": facility}}


def line(index, coords, distance, facility="11"):
    return {"type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[lng, lat] for lat, lng in coords]},
            "properties": {"index": index, "distance": distance, "time": 0, "facilityType": facility}}


# TMAP 보행자 경로 안내의 실제 응답(2026-11-29, 숭실대 정문 안쪽 → 숭실대중문앞 정류소)의 모양을 본떠
# 손으로 만든 값이다. 점과 선이 번갈아 나오고, 종류(facilityType)는 글자로 온다. "15"가 횡단보도다.
# 거리는 실제 응답과 같게, 좌표는 소수 넷째~다섯째 자리로 줄여 적었다.
ROUTE = {
    "type": "FeatureCollection",
    "features": [
        point(0, 37.49628, 126.95754, turn_type=200),
        line(1, [(37.49628, 126.95754), (37.49623, 126.95685)], 67),
        point(6, 37.49623, 126.95685, turn_type=12),
        line(7, [(37.49623, 126.95685), (37.49544, 126.95671)], 89),
        point(8, 37.49544, 126.95671, turn_type=12),
        line(9, [(37.49544, 126.95671), (37.49542, 126.95686)], 14),
        point(10, 37.49542, 126.95686, turn_type=213, facility="15"),   # 우측 횡단보도
        line(11, [(37.49542, 126.95686), (37.49520, 126.95681)], 25, facility="15"),
        point(12, 37.49520, 126.95681, turn_type=12),
        line(13, [(37.49520, 126.95681), (37.49516, 126.95706)], 22),
        point(14, 37.49516, 126.95706, turn_type=201),
    ],
}
# 전국횡단보도표준데이터의 실제 줄 (사당로 22). 신호등이 있는 것과 없는 것이 3 m 간격으로 붙어 있다.
SIGNAL = CrosswalkInfo("06-0000006277", "사당로 22", 37.4951109, 126.9568675, 7.6, True, 22, 34)
NO_SIGNAL = CrosswalkInfo("06-0000037586", "사당로 22", 37.4951109, 126.9568992, 8.8, False, None, None)
FAR = CrosswalkInfo("06-0000006271", "상도로 378", 37.49581433, 126.9540602, 29.5, True, 37, 100)


# ---------------------------------------------------------------- 응답 읽기
def test_parse_finds_total_distance_and_the_crossing():
    route = parse_tmap_route(ROUTE)
    assert route.total_m == 67 + 89 + 14 + 25 + 22
    assert route.flat_m == route.total_m  # 지하보도나 계단이 없는 길은 평지로 친 거리가 그대로다
    assert len(route.crossings) == 1
    crossing = route.crossings[0]
    assert crossing.at_m == 67 + 89 + 14       # 횡단보도보다 앞의 선들을 더한 값
    assert crossing.length_m == 25
    assert crossing.path == ((37.49542, 126.95686), (37.49520, 126.95681))


def test_parse_follows_index_order_not_list_order():
    # 목록의 순서가 섞여 있어도 순번(index)대로 읽는다.
    shuffled = {"features": list(reversed(ROUTE["features"]))}
    assert parse_tmap_route(shuffled) == parse_tmap_route(ROUTE)


def test_parse_route_without_crosswalk():
    # 지하보도("14")로만 가는 길에는 횡단보도가 없다. (숭실대입구역에서 오는 실제 길이 그랬다)
    data = {"features": [line(1, [(37.4963, 126.9537), (37.4956, 126.9542)], 85, facility="14"),
                         line(3, [(37.4956, 126.9542), (37.4952, 126.9571)], 315)]}
    route = parse_tmap_route(data)
    assert route.total_m == 400
    assert route.crossings == ()


def test_parse_counts_slow_sections_as_longer_flat_distance():
    # 지하보도 85 m는 평지보다 느리게 간다(설정값의 비율) → 평지 85 ÷ 비율만큼을 걷는 것과 같다.
    data = {"features": [line(1, [(37.4963, 126.9537), (37.4956, 126.9542)], 85, facility="14"),
                         line(3, [(37.4956, 126.9542), (37.4952, 126.9571)], 315)]}
    route = parse_tmap_route(data)
    assert route.total_m == 400
    assert route.flat_m == pytest.approx(85 / SLOW_FACTOR["14"] + 315)
    assert route.flat_m > route.total_m
    # 비율을 따로 주면 그 값을 쓴다. 비워 주면 전부 평지로 본다.
    assert parse_tmap_route(data, slow_factor={"14": 0.5}).flat_m == 85 / 0.5 + 315
    assert parse_tmap_route(data, slow_factor={}).flat_m == 400


def test_parse_puts_the_crossing_after_the_slow_section_in_flat_distance():
    # 계단("17") 37 m를 지난 뒤에 횡단보도가 있으면, 횡단보도까지의 거리도 평지로 친 값이다.
    data = {"features": [line(1, [(37.5, 127.0), (37.5003, 127.0)], 37, facility="17"),
                         line(3, [(37.5003, 127.0), (37.5004, 127.0)], 11, facility="15")]}
    route = parse_tmap_route(data)
    assert route.crossings[0].at_m == pytest.approx(37 / SLOW_FACTOR["17"])
    assert route.flat_m == pytest.approx(37 / SLOW_FACTOR["17"] + 11)
    assert route.total_m == 48


def test_parse_rejects_impossible_factor():
    data = {"features": [line(1, [(37.5, 127.0), (37.5003, 127.0)], 37, facility="14")]}
    for bad in (0, -0.5, 1.5):
        with pytest.raises(ValueError):
            parse_tmap_route(data, slow_factor={"14": bad})


def test_parse_accepts_facility_type_as_number():
    # 문서에는 수로 적혀 있고 실제로는 글자로 온다. 둘 다 받는다.
    data = {"features": [line(1, [(37.5, 127.0), (37.5001, 127.0)], 11, facility=15)]}
    assert len(parse_tmap_route(data).crossings) == 1


@pytest.mark.parametrize("data", [None, {}, {"features": None}, {"features": []}, {"features": [point(0, 37.5, 127.0)]},
                                  {"error": {"code": "INVALID_API_KEY"}}, "글자"])
def test_parse_returns_none_for_unusable_response(data):
    assert parse_tmap_route(data) is None


def test_parse_tolerates_broken_pieces():
    # 거리가 수가 아닌 선은 0 m로, 좌표가 이상한 점은 빼고 읽는다. 모양이 다른 항목은 건너뛴다.
    data = {"features": [
        "글자", {"geometry": None},
        line(1, [(37.5, 127.0), (37.5001, 127.0)], "열일곱"),
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[127.0, 37.5001], ["x", 1], [127.0]]},
         "properties": {"index": 3, "distance": 12, "facilityType": "15"}},
    ]}
    route = parse_tmap_route(data)
    assert (route.total_m, route.flat_m) == (12, 12)
    assert route.crossings == (Crossing(at_m=0, length_m=12, path=((37.5001, 127.0),)),)


# ---------------------------------------------------------------- 자료와 잇기
def test_match_crossing_picks_the_signalled_crosswalk_nearby():
    crossing = parse_tmap_route(ROUTE).crossings[0]
    # 자료의 점은 건너는 길의 끝에서 10 m쯤 떨어져 있다. 그래도 30 m 안이라 찾는다.
    assert match_crossing(crossing, [FAR, NO_SIGNAL, SIGNAL]) == SIGNAL
    # 신호등을 따지지 않으면 더 가까운 쪽이 나온다.
    assert match_crossing(crossing, [SIGNAL, NO_SIGNAL], signal_only=False) in (SIGNAL, NO_SIGNAL)


def test_match_crossing_returns_none_when_nothing_is_near():
    crossing = parse_tmap_route(ROUTE).crossings[0]
    assert match_crossing(crossing, [FAR]) is None           # 250 m쯤 떨어져 있다
    assert match_crossing(crossing, [NO_SIGNAL]) is None     # 신호등이 있는 줄이 없다
    assert match_crossing(crossing, []) is None
    assert match_crossing(Crossing(0, 10, ()), [SIGNAL]) is None  # 좌표를 못 읽은 횡단보도
    assert match_crossing(crossing, [SIGNAL], max_m=5) is None    # 거리를 좁히면 못 찾는다


# ---------------------------------------------------------------- 계산에 넣을 목록
def test_crosswalks_on_route_builds_values_for_time_to_stop():
    route = parse_tmap_route(ROUTE)
    crosswalks, unmatched = crosswalks_on_route(route, [FAR, NO_SIGNAL, SIGNAL])
    assert unmatched == 0
    assert len(crosswalks) == 1
    c = crosswalks[0]
    assert (c.at_m, c.green_sec, c.red_sec, c.signal) == (170, 22, 34, None)
    assert c.length_m == 25  # 자료의 7.6 m가 아니라 TMAP이 준, 실제로 건너는 거리를 쓴다

    # 그대로 걸리는 시간 계산에 들어간다. 217 m를 1.2 m/s로 걷고, 신호를 몰라 0 ~ 빨강 34초 + 뛰어 건너는 시간.
    low, high = time_to_stop(route.flat_m, 1.2, crosswalks=crosswalks)
    assert low == pytest.approx(217 / 1.2)
    assert high == pytest.approx(217 / 1.2 + 34 + 25 / 2.2)


def test_crosswalks_on_route_attaches_realtime_signal_by_id():
    route = parse_tmap_route(ROUTE)
    signal = Signal(-4, True, 12)
    crosswalks, _ = crosswalks_on_route(route, [SIGNAL], signals={"06-0000006277": signal})
    assert crosswalks[0].signal == signal


def test_crosswalks_on_route_tells_no_signal_from_unknown():
    route = parse_tmap_route(ROUTE)
    # 자료에 신호등이 없는 줄만 있다 → 기다리지 않는 횡단보도다. 모르는 것이 아니다.
    assert crosswalks_on_route(route, [FAR, NO_SIGNAL]) == ([], 0)
    # 자료에 아무 줄도 없다 → 신호를 알 수 없다. 수를 센다.
    assert crosswalks_on_route(route, [FAR]) == ([], 1)
    assert crosswalks_on_route(route, []) == ([], 1)
    # 신호등은 있는데 초록·빨강 시간이 비어 있다 → 신호를 알 수 없다.
    blank = SIGNAL._replace(green_sec=None, red_sec=None)
    assert crosswalks_on_route(route, [blank]) == ([], 1)


# ---------------------------------------------------------------- 실시간 신호를 받을 횡단보도
def test_realtime_targets_picks_long_red_only(monkeypatch):
    import runornot

    route = parse_tmap_route(ROUTE)
    # 사당로 22는 빨강 34초다. 기준(60초)보다 짧아서 실시간을 받지 않는다.
    assert realtime_targets(route, [SIGNAL, NO_SIGNAL, FAR]) == []
    # 같은 자리가 빨강 100초라면 받는다.
    long_red = SIGNAL._replace(red_sec=100)
    assert realtime_targets(route, [long_red, NO_SIGNAL]) == [long_red]
    # 기준을 따로 주거나 설정값을 바꾸면 그 값을 따른다.
    assert realtime_targets(route, [SIGNAL], min_red_sec=30) == [SIGNAL]
    monkeypatch.setattr(runornot, "REALTIME_RED_SEC", 30)
    assert realtime_targets(route, [SIGNAL]) == [SIGNAL]


def test_realtime_targets_lists_each_crosswalk_once():
    # 같은 횡단보도를 두 번 지나는 길이어도 한 번만 받는다.
    twice = {"features": ROUTE["features"] + [line(15, [(37.49520, 126.95681), (37.49542, 126.95686)], 25, facility="15")]}
    long_red = SIGNAL._replace(red_sec=100)
    assert realtime_targets(parse_tmap_route(twice), [long_red]) == [long_red]
