import pytest

from crosswalks import CrosswalkInfo
from runornot import Signal, time_to_stop
from signals import Intersection
from signalstore import put_pattern
from walkroute import (
    SLOW_FACTOR,
    Crossing,
    crosswalks_on_route,
    match_crossing,
    parse_tmap_route,
    crosswalks_with_signals,
    intersections_on_route,
    realtime_targets,
)


def point(index, lat, lng, turn_type=11, facility="11"):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lng, lat]},
            "properties": {"index": index, "turnType": turn_type, "facilityType": facility}}


def line(index, coords, distance, facility="11"):
    return {"type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[lng, lat] for lat, lng in coords]},
            "properties": {"index": index, "distance": distance, "time": 0, "facilityType": facility}}


# TMAP 보행자 경로 안내의 응답이 어떤 모양으로 오는지를 본떠
# 손으로 만든 값이다. 점과 선이 번갈아 나오고, 종류(facilityType)는 글자로 온다. "15"가 횡단보도다.
# 거리와 좌표는 지어낸 값이다. TMAP에서 받은 값은 약관(저장 후 24시간 넘게 쓸 수 없다)에 따라 넣지 않는다.
# 길의 생김새만 실제와 비슷하게 잡았다: 보도 세 구간 → 횡단보도 → 보도 한 구간, 횡단보도는 사당로 22 근처.
ROUTE = {
    "type": "FeatureCollection",
    "features": [
        point(0, 37.49620, 126.95750, turn_type=200),
        line(1, [(37.49620, 126.95750), (37.49620, 126.95690)], 60),
        point(6, 37.49620, 126.95690, turn_type=12),
        line(7, [(37.49620, 126.95690), (37.49548, 126.95690)], 80),
        point(8, 37.49548, 126.95690, turn_type=11),
        line(9, [(37.49548, 126.95690), (37.49537, 126.95690)], 12),
        point(10, 37.49537, 126.95690, turn_type=211, facility="15"),   # 횡단보도
        line(11, [(37.49537, 126.95690), (37.49519, 126.95690)], 20, facility="15"),
        point(12, 37.49519, 126.95690, turn_type=12),
        line(13, [(37.49519, 126.95690), (37.49519, 126.95710)], 18),
        point(14, 37.49519, 126.95710, turn_type=201),
    ],
}
# 전국횡단보도표준데이터의 실제 줄 (사당로 22). 신호등이 있는 것과 없는 것이 3 m 간격으로 붙어 있다.
SIGNAL = CrosswalkInfo("06-0000006277", "사당로 22", 37.4951109, 126.9568675, 7.6, True, 22, 34)
NO_SIGNAL = CrosswalkInfo("06-0000037586", "사당로 22", 37.4951109, 126.9568992, 8.8, False, None, None)
FAR = CrosswalkInfo("06-0000006271", "상도로 378", 37.49581433, 126.9540602, 29.5, True, 37, 100)


# ---------------------------------------------------------------- 응답 읽기
def test_parse_finds_total_distance_and_the_crossing():
    route = parse_tmap_route(ROUTE)
    assert route.total_m == 60 + 80 + 12 + 20 + 18
    assert route.flat_m == route.total_m  # 지하보도나 계단이 없는 길은 평지로 친 거리가 그대로다
    assert len(route.crossings) == 1
    crossing = route.crossings[0]
    assert crossing.at_m == 60 + 80 + 12       # 횡단보도보다 앞의 선들을 더한 값
    assert crossing.length_m == 20
    assert crossing.path == ((37.49537, 126.95690), (37.49519, 126.95690))


def test_parse_follows_index_order_not_list_order():
    # 목록의 순서가 섞여 있어도 순번(index)대로 읽는다.
    shuffled = {"features": list(reversed(ROUTE["features"]))}
    assert parse_tmap_route(shuffled) == parse_tmap_route(ROUTE)


def test_parse_route_without_crosswalk():
    # 지하보도("14")로 가는 길에는 횡단보도가 없을 수 있다. (큰길을 지하 통로로 건너는 길)
    data = {"features": [line(1, [(37.4963, 126.9537), (37.4956, 126.9542)], 90, facility="14"),
                         line(3, [(37.4956, 126.9542), (37.4952, 126.9571)], 310)]}
    route = parse_tmap_route(data)
    assert route.total_m == 400
    assert route.crossings == ()


def test_parse_counts_slow_sections_as_longer_flat_distance():
    # 지하보도 90 m는 평지보다 느리게 간다(설정값의 비율) → 평지 90 ÷ 비율만큼을 걷는 것과 같다.
    data = {"features": [line(1, [(37.4963, 126.9537), (37.4956, 126.9542)], 90, facility="14"),
                         line(3, [(37.4956, 126.9542), (37.4952, 126.9571)], 310)]}
    route = parse_tmap_route(data)
    assert route.total_m == 400
    assert route.flat_m == pytest.approx(90 / SLOW_FACTOR["14"] + 310)
    assert route.flat_m > route.total_m
    # 비율을 따로 주면 그 값을 쓴다. 비워 주면 전부 평지로 본다.
    assert parse_tmap_route(data, slow_factor={"14": 0.5}).flat_m == 90 / 0.5 + 310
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
    assert (c.at_m, c.green_sec, c.red_sec, c.signal) == (152, 22, 34, None)
    assert c.length_m == 20  # 자료의 7.6 m가 아니라 걷는 길에서 온, 실제로 건너는 거리를 쓴다

    # 그대로 걸리는 시간 계산에 들어간다. 190 m를 1.2 m/s로 걷고, 신호를 몰라 0 ~ 빨강 34초 + 뛰어 건너는 시간.
    low, high = time_to_stop(route.flat_m, 1.2, crosswalks=crosswalks)
    assert low == pytest.approx(190 / 1.2)
    assert high == pytest.approx(190 / 1.2 + 34 + 20 / 2.2)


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
    twice = {"features": ROUTE["features"] + [line(15, [(37.49519, 126.95690), (37.49537, 126.95690)], 20, facility="15")]}
    long_red = SIGNAL._replace(red_sec=100)
    assert realtime_targets(parse_tmap_route(twice), [long_red]) == [long_red]


# ---------------------------------------------------------------- 실시간 신호와 재 둔 모양으로 잇기
# 지어낸 신호 교차로. 위 ROUTE의 횡단보도(37.49537~37.49519, 126.95690)에서 서쪽으로 약 19 m에 가운데가 있다.
# 그래서 이 횡단보도는 교차로의 동쪽 갈래에 있고, 신호 이름은 "남"(st)이다.
GATE = Intersection("2589", "숭실대정문", 37.49530, 126.95668)
ELSEWHERE = Intersection("2590", "숭실대후문", 37.49502, 126.95891)
DEPARTED = 1_795_923_000.0                 # 2026-11-29 일요일 낮 (에포크 초)
TWO_REDS = ((22.0, 62.0), (22.0, 34.5))    # 숭실대정문에서 잰 모양


def tdata_row(stamped, **codes):
    data = {"itstId": "2589", "trsmUtcTime": stamped * 1000}
    for code, (status, tenths) in codes.items():
        data[code + "PdsgStatNm"], data[code + "PdsgRmdrCs"] = status, tenths
    return data


def measured(pattern=TWO_REDS, measured_at=DEPARTED - 3600):
    """그 교차로의 북·남 두 이름에 같은 모양을 재 둔 것. (한 시간 전에 쟀다)"""
    store = {}
    put_pattern(store, "2589", "nt", pattern, measured_at)
    put_pattern(store, "2589", "st", pattern, measured_at)
    return store


def test_intersections_on_route_finds_where_to_fetch_signals():
    route = parse_tmap_route(ROUTE)
    assert intersections_on_route(route, [ELSEWHERE, GATE]) == [GATE]
    assert intersections_on_route(route, [ELSEWHERE]) == []          # 180 m쯤 떨어진 교차로는 이 횡단보도의 것이 아니다
    assert intersections_on_route(route, []) == []


def test_crosswalks_with_signals_uses_the_measured_pattern_and_live_signal():
    route = parse_tmap_route(ROUTE)
    # 출발하기 4초 전에 만들어진 값: "빨강, 50초 남음". 북과 남이 같은 값으로 온다.
    row = tdata_row(DEPARTED - 4, nt=("stop-And-Remain", 500), st=("stop-And-Remain", 500))
    crosswalks, unknown = crosswalks_with_signals(route, [SIGNAL, NO_SIGNAL], [GATE], measured(),
                                                  {"2589": (DEPARTED - 1, row)}, DEPARTED)
    assert unknown == 0 and len(crosswalks) == 1
    c = crosswalks[0]
    assert c.pattern == TWO_REDS                  # 자료의 "초록 22·빨강 34"가 아니라 잰 모양을 쓴다
    assert c.signal == Signal(-4, False, 50.0)    # 출발한 순간을 0으로 잰 시각으로 바뀌어 있다
    assert (c.at_m, c.length_m) == (152, 20)
    # "빨강, 50초 남음"은 긴 빨강(62초)일 수밖에 없다. 그래서 걸리는 시간이 범위가 아니라 값 하나로 나온다.
    # 152 m를 1.2 m/s로 걸어 126.67초 뒤에 닿는다. 값이 찍힌 뒤로는 130.67초다.
    # 빨강 50초 → 초록 22초(72초까지) → 짧은 빨강 34.5초(106.5초까지) → 초록 22초(128.5초까지) → 긴 빨강.
    # 긴 빨강이 켜진 지 2.17초이므로 59.83초를 기다린다. 걷는 시간은 190 ÷ 1.2 = 158.33초.
    low, high = time_to_stop(route.flat_m, 1.2, crosswalks=crosswalks)
    assert low == high == pytest.approx(190 / 1.2 + 62 - (130 + 2 / 3 - 128.5))


def test_crosswalks_with_signals_picks_the_direction_when_they_differ():
    route = parse_tmap_route(ROUTE)
    # 방향마다 값이 다른 교차로: 동쪽 갈래의 횡단보도이므로 "남"의 값과 "남"의 모양을 쓴다.
    row = tdata_row(DEPARTED - 3, nt=("stop-And-Remain", 950), st=("protected-Movement-Allowed", 180))
    store = {}
    put_pattern(store, "2589", "nt", ((29.0, 111.0),), DEPARTED - 3600)
    put_pattern(store, "2589", "st", ((31.0, 109.0),), DEPARTED - 3600)
    crosswalks, unknown = crosswalks_with_signals(route, [], [GATE], store, {"2589": (DEPARTED, row)}, DEPARTED)
    assert unknown == 0
    assert crosswalks[0].pattern == ((31.0, 109.0),)
    assert crosswalks[0].signal == Signal(-3, True, 18.0)


def test_crosswalks_with_signals_falls_back_to_the_data_file():
    route = parse_tmap_route(ROUTE)
    row = tdata_row(DEPARTED - 4, nt=("stop-And-Remain", 500), st=("stop-And-Remain", 500))
    received = {"2589": (DEPARTED - 1, row)}
    expected = crosswalks_on_route(route, [SIGNAL, NO_SIGNAL])   # 횡단보도 자료만으로 만든 것 (실시간 신호 없음)

    # 재 둔 모양이 없다 / 다른 시간대에 잰 모양뿐이다 / 신호를 받지 못했다 / 멈춘 자료다 → 자료의 값으로 계산한다.
    night = {}
    put_pattern(night, "2589", "st", TWO_REDS, DEPARTED - 13 * 3600)   # 토요일 밤에 잰 것
    put_pattern(night, "2589", "nt", TWO_REDS, DEPARTED - 13 * 3600)
    stale = {"2589": (DEPARTED, tdata_row(DEPARTED - 300, nt=("stop-And-Remain", 500), st=("stop-And-Remain", 500)))}
    for store, got in (({}, received), (night, received), (measured(), {}), (measured(), stale)):
        assert crosswalks_with_signals(route, [SIGNAL, NO_SIGNAL], [GATE], store, got, DEPARTED) == expected

    # 받은 값이 재 둔 모양으로는 있을 수 없다("빨강, 80초 남음"인데 빨강은 62초까지) → 모양이 바뀐 것이다. 쓰지 않는다.
    changed = {"2589": (DEPARTED - 1, tdata_row(DEPARTED - 4, nt=("stop-And-Remain", 800), st=("stop-And-Remain", 800)))}
    assert crosswalks_with_signals(route, [SIGNAL, NO_SIGNAL], [GATE], measured(), changed, DEPARTED) == expected


def test_crosswalks_with_signals_counts_what_it_cannot_know():
    route = parse_tmap_route(ROUTE)
    # 신호 교차로가 곁에 있는데 계산에 쓸 값을 못 얻었고, 횡단보도 자료에도 신호 줄이 없다 → 신호를 알 수 없다.
    assert crosswalks_with_signals(route, [NO_SIGNAL], [GATE], {}, {}, DEPARTED) == ([], 1)
    assert crosswalks_with_signals(route, [], [GATE], {}, {}, DEPARTED) == ([], 1)
    # 신호 교차로가 없고 자료에 신호등이 없는 줄만 있다 → 기다리지 않는 횡단보도다.
    assert crosswalks_with_signals(route, [NO_SIGNAL], [], {}, {}, DEPARTED) == ([], 0)
    # 신호 교차로도 없고 자료에도 없다 → 신호를 알 수 없다.
    assert crosswalks_with_signals(route, [], [], {}, {}, DEPARTED) == ([], 1)
