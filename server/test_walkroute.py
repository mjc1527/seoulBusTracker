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
    unsignalized,
    parse_tmap_route,
    crosswalks_with_signals,
    intersections_on_route,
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


def test_parse_skips_a_crosswalk_that_is_not_there():
    # 2026-12-05 사당로 숭실대정문 동쪽 골목 어귀: 길 안내는 8 m 횡단보도라고 하지만 실제로는 없다 (NOT_CROSSWALKS).
    # 거리는 그대로 걷고, 횡단보도로는 세지 않는다
    data = {"features": [line(1, [(37.49521, 126.95690), (37.49522, 126.95667)], 20),
                         line(3, [(37.49522, 126.95667), (37.495232, 126.95658)], 8, facility="15"),
                         line(5, [(37.495232, 126.95658), (37.49524, 126.95630)], 25)]}
    route = parse_tmap_route(data)
    assert route.total_m == 53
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


def test_crosswalks_with_signals_uses_the_live_signal_with_borrowed_lengths():
    # 2026-12-04: 이 시간대에 재 둔 모양이 없거나 어긋나도, 받은 실시간 신호는 쓴다 (예전에는 횡단보도 자료로만 계산했다).
    # 지금 빨강이 끝날 때까지는 실시간 값 그대로, 그 뒤의 초록·빨강 길이만 빌린다 (walkroute.live_lengths).
    route = parse_tmap_route(ROUTE)
    row = tdata_row(DEPARTED - 4, nt=("stop-And-Remain", 500), st=("stop-And-Remain", 500))   # 빨강, 50초 남음
    received = {"2589": (DEPARTED - 1, row)}

    def first(store, got):
        crosswalks, unknown = crosswalks_with_signals(route, [SIGNAL, NO_SIGNAL], [GATE], store, got, DEPARTED)
        assert unknown == 0
        return crosswalks[0]

    # 재 둔 모양이 없다 → 길이는 횡단보도 자료(초록 22, 빨강 34). 남은 50초가 자료의 빨강보다 길어 빨강을 50초로 늘린다
    c = first({}, received)
    assert (c.signal.is_green, c.signal.remain_sec, c.signal.t) == (False, 50.0, -4.0)
    assert c.pattern == ((22.0, 50.0),)

    # 다른 시간대(토요일 밤)에 잰 모양뿐이다 → 그 모양의 길이를 빌린다
    night = {}
    put_pattern(night, "2589", "st", TWO_REDS, DEPARTED - 13 * 3600)
    put_pattern(night, "2589", "nt", TWO_REDS, DEPARTED - 13 * 3600)
    c = first(night, received)
    assert c.signal.remain_sec == 50.0 and c.pattern == TWO_REDS

    # 받은 값이 재 둔 모양으로는 있을 수 없다("빨강, 80초 남음"인데 빨강은 62초까지) → 실시간 값은 쓰고 빨강을 80초로 늘린다
    changed = {"2589": (DEPARTED - 1, tdata_row(DEPARTED - 4, nt=("stop-And-Remain", 800), st=("stop-And-Remain", 800)))}
    c = first(measured(), changed)
    assert c.signal.remain_sec == 80.0 and c.pattern == ((22.0, 80.0), (22.0, 80.0))


def test_crosswalks_with_signals_falls_back_to_the_data_file_without_a_live_signal():
    route = parse_tmap_route(ROUTE)
    expected = crosswalks_on_route(route, [SIGNAL, NO_SIGNAL])   # 횡단보도 자료만으로 만든 것 (실시간 신호 없음)
    assert crosswalks_with_signals(route, [SIGNAL, NO_SIGNAL], [GATE], {}, {}, DEPARTED) == expected


def test_crosswalks_with_signals_counts_what_it_cannot_know():
    route = parse_tmap_route(ROUTE)
    # 신호 교차로가 곁에 있어도, 둘레 20 m의 자료가 모두 "보행등 없음"이면 기다리지 않는다 (2026-12-03 서울시 자료)
    assert crosswalks_with_signals(route, [NO_SIGNAL], [GATE], {}, {}, DEPARTED) == ([], 0)
    assert crosswalks_with_signals(route, [], [GATE], {}, {}, DEPARTED) == ([], 1)
    # 신호 교차로가 없고 자료에 신호등이 없는 줄만 있다 → 기다리지 않는 횡단보도다.
    assert crosswalks_with_signals(route, [NO_SIGNAL], [], {}, {}, DEPARTED) == ([], 0)
    # 신호 교차로도 없고 자료에도 없다 → 신호를 알 수 없다.
    assert crosswalks_with_signals(route, [], [], {}, {}, DEPARTED) == ([], 1)


def test_crosswalks_with_signals_uses_the_stored_pattern_as_a_range_without_a_live_signal():
    route = parse_tmap_route(ROUTE)
    stale = {"2589": (DEPARTED, tdata_row(DEPARTED - 300, nt=("stop-And-Remain", 500), st=("stop-And-Remain", 500)))}
    changing = {"2589": (DEPARTED, tdata_row(DEPARTED - 3, nt=("stop-And-Remain", 5), st=("stop-And-Remain", 5)))}
    # 신호를 받지 못했다 / 멈춘 자료다 / 색이 바뀌는 순간이라 버려졌다 → 실시간 값은 없지만 재 둔 모양은 있다.
    # 횡단보도 자료의 "빨강 34초"가 아니라, 재 둔 모양의 가장 긴 빨강(62초)까지 기다릴 수 있다고 본다.
    for got in ({}, stale, changing):
        crosswalks, unknown = crosswalks_with_signals(route, [SIGNAL, NO_SIGNAL], [GATE], measured(), got, DEPARTED)
        assert unknown == 0
        c = crosswalks[0]
        assert (c.signal, c.pattern, c.red_sec, c.length_m) == (None, TWO_REDS, 62.0, 20)
        low, high = time_to_stop(route.flat_m, 1.2, crosswalks=crosswalks)
        assert low == pytest.approx(190 / 1.2)
        assert high == pytest.approx(190 / 1.2 + 62 + 20 / 2.2)
    # 횡단보도 자료가 없어도 재 둔 모양이 있으면 "모른다"가 아니다.
    assert crosswalks_with_signals(route, [], [GATE], measured(), {}, DEPARTED)[1] == 0


def test_crosswalks_with_signals_picks_the_stored_pattern_of_my_direction():
    route = parse_tmap_route(ROUTE)
    store = {}
    put_pattern(store, "2589", "nt", ((29.0, 111.0),), DEPARTED - 3600)
    put_pattern(store, "2589", "st", ((31.0, 109.0),), DEPARTED - 3600)
    put_pattern(store, "2589", "wt", ((25.0, 78.0), (25.0, 12.0)), DEPARTED - 3600)
    # 실시간 값이 없어도 어느 방향인지는 건너는 자리로 안다. 동쪽 갈래의 횡단보도 → "남"의 모양.
    crosswalks, _ = crosswalks_with_signals(route, [], [GATE], store, {}, DEPARTED)
    assert crosswalks[0].pattern == ((31.0, 109.0),)
    # 방향을 알 수 없는 횡단보도(교차로 가운데에 있고 걷는 방향과 나란한 이름이 없다)는 빨강이 가장 긴 모양을 쓴다.
    centered = Intersection("2589", "가운데", 37.49528, 126.95690)
    only_west = {}
    put_pattern(only_west, "2589", "wt", ((25.0, 78.0), (25.0, 12.0)), DEPARTED - 3600)
    put_pattern(only_west, "2589", "et", ((36.0, 144.0),), DEPARTED - 3600)
    crosswalks, _ = crosswalks_with_signals(route, [], [centered], only_west, {}, DEPARTED)
    assert crosswalks[0].pattern == ((36.0, 144.0),)


def test_crosswalks_with_signals_does_not_borrow_another_directions_signal():
    route = parse_tmap_route(ROUTE)
    store = {}
    put_pattern(store, "2589", "nt", ((29.0, 111.0),), DEPARTED - 3600)
    put_pattern(store, "2589", "st", ((31.0, 109.0),), DEPARTED - 3600)
    # 내가 건널 방향("남")의 값은 0.5초 남아 버려지고, 다른 방향("북")의 값만 남았다.
    # 북의 신호로 계산하면 틀린 답이 된다. 실시간 값 없이, 남의 재 둔 모양으로 범위를 잡는다.
    row = tdata_row(DEPARTED - 3, nt=("stop-And-Remain", 950), st=("stop-And-Remain", 5))
    crosswalks, _ = crosswalks_with_signals(route, [], [GATE], store, {"2589": (DEPARTED, row)}, DEPARTED)
    assert crosswalks[0].signal is None
    assert crosswalks[0].pattern == ((31.0, 109.0),)


@pytest.mark.parametrize("data", [
    {"features": [{"geometry": "글자", "properties": {}}]},
    {"features": [{"geometry": {"type": "LineString", "coordinates": [[127.0, 37.5]]}, "properties": "글자"}]},
    {"features": [{"geometry": {"type": "LineString", "coordinates": 5}, "properties": {"index": 1, "distance": 5, "facilityType": "15"}}]},
    {"features": [{"geometry": {"type": "LineString", "coordinates": [{"a": 1}, None, "xy"]}, "properties": {"index": 1, "distance": 5, "facilityType": "15"}}]},
    {"features": [{"geometry": {"type": "LineString", "coordinates": None}, "properties": {"index": "하나", "distance": None, "facilityType": None}}]},
])
def test_parse_never_raises_on_odd_shapes(data):
    # 바깥에서 온 응답이 어떤 모양이어도 오류를 내지 않는다. 읽을 수 있는 만큼만 읽는다.
    route = parse_tmap_route(data)
    assert route is None or route.total_m >= 0


def test_crosswalks_with_signals_marks_each_crossing_for_the_map():
    route = parse_tmap_route(ROUTE)
    # 재 둔 모양과 실시간 신호가 있으면 신호등 표시(live), 받은 순간의 신호도 함께
    row = tdata_row(DEPARTED - 4, nt=("stop-And-Remain", 500), st=("stop-And-Remain", 500))
    marks: list = []
    crosswalks_with_signals(route, [SIGNAL, NO_SIGNAL], [GATE], measured(), {"2589": (DEPARTED - 1, row)}, DEPARTED,
                            marks=marks)
    assert len(marks) == 1
    m = marks[0]
    assert (m["kind"], m["source"], m["atM"], m["lengthM"]) == ("signal", "live", 152, 20)
    assert m["lightAt"] == {"green": False, "remainSec": 50} and m["pattern"] == [[22, 62], [22, 34.5]]
    assert 37 < m["lat"] < 38 and 126 < m["lng"] < 128
    # 신호를 알 수 없으면 unknown, 신호등이 없는 횡단보도이면 free
    marks = []
    crosswalks_with_signals(route, [], [GATE], {}, {}, DEPARTED, marks=marks)
    assert [m["kind"] for m in marks] == ["unknown"]
    marks = []
    crosswalks_with_signals(route, [NO_SIGNAL], [], {}, {}, DEPARTED, marks=marks)
    assert [m["kind"] for m in marks] == ["free"]
    # 자료의 신호 시간만 있으면 data
    marks = []
    crosswalks_with_signals(route, [SIGNAL], [], {}, {}, DEPARTED, marks=marks)
    assert [(m["kind"], m["source"]) for m in marks] == [("signal", "data")]


def test_walk_line_joins_the_lines_in_order_without_repeats():
    from walkroute import walk_line
    data = {"features": [
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[126.961, 37.495], [126.962, 37.496]]},
         "properties": {"index": 3}},
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [126.960, 37.494]}, "properties": {"index": 0}},
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[126.960, 37.494], [126.961, 37.495]]},
         "properties": {"index": 1}},
    ]}
    assert walk_line(data) == [[37.494, 126.96], [37.495, 126.961], [37.496, 126.962]]
    assert walk_line(None) == [] and walk_line({"features": "x"}) == []

# ---------------------------------------------------------------- 출구에서 끊기
from subway_data import Exit
from walkroute import cut_at_exit


def _walk3():
    """동쪽으로 세 선: 0→100 m, 횡단보도 100→130 m, 130→230 m (위도 37.5, 경도 1 m ≈ 0.0000113)."""
    x = lambda m: 127.0 + m * 0.0000113
    line = lambda i, a, b, kind=0: {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[x(a), 37.5], [x((a + b) / 2), 37.5], [x(b), 37.5]]},
                                    "properties": {"index": i, "distance": b - a, "facilityType": kind}}
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [x(0), 37.5]}, "properties": {"index": 0}},
        line(1, 0, 100), line(2, 100, 130, 15), line(3, 130, 230)]}, x


def test_cut_at_exit_stops_before_crossing():
    data, x = _walk3()
    gate = Exit(37.5, x(95), "4")
    cut, hit = cut_at_exit(data, [gate])
    assert hit == gate
    route = parse_tmap_route(cut)
    assert route.crossings == () and 90 < route.total_m < 101


def test_cut_at_exit_leaving_keeps_after_last_touch():
    data, x = _walk3()
    cut, hit = cut_at_exit(data, [Exit(37.5, x(140), "2")], at_end=False)
    assert hit.ref == "2"
    route = parse_tmap_route(cut)
    assert route.crossings == () and 80 < route.total_m < 101


def test_cut_at_exit_no_touch_keeps_route():
    data, x = _walk3()
    cut, hit = cut_at_exit(data, [Exit(37.6, x(95), "1")])
    assert hit is None and cut is data


def test_side_exit_picks_exit_before_crossing():
    from walkroute import side_exit
    data, x = _walk3()
    station = (37.5, x(230))
    near_side = Exit(37.5003, x(90), "3")    # 건너기 전 쪽 (건너는 곳 시작에서 30 m쯤)
    far_side = Exit(37.5003, x(140), "2")    # 건넌 쪽
    assert side_exit(data, [near_side, far_side], station) == near_side
    assert side_exit(data, [far_side], station) is None
    assert side_exit(data, [far_side], station, at_end=False) == far_side
    assert side_exit(data, [near_side], (37.6, x(230))) is None   # 역 앞에서 건너지 않는다


def test_walk_from_keeps_rest_of_route_from_where_i_am():
    from walkroute import walk_from
    data, x = _walk3()
    rest = parse_tmap_route(walk_from(data, (37.50005, x(50))))   # 첫 선 가운데, 길에서 5 m 옆
    assert 175 < rest.total_m < 185 and len(rest.crossings) == 1
    on_cross = parse_tmap_route(walk_from(data, (37.5, x(115))))  # 횡단보도를 건너는 중
    assert 110 < on_cross.total_m < 120 and on_cross.crossings[0].length_m < 20
    assert walk_from(data, (37.501, x(50))) is None              # 길에서 110 m 벗어났다


def test_is_detour_when_walk_is_much_longer_than_straight():
    from walkroute import is_detour
    data, x = _walk3()   # 230 m 길
    assert not is_detour(data, (37.5, x(0)), (37.5, x(230)))          # 곧게 간다
    assert not is_detour(data, (37.5, x(0)), (37.5, x(50)))           # 돌아가도 300 m보다 짧다
    long = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[x(0), 37.5], [x(600), 37.5]]},
         "properties": {"index": 1, "distance": 600}}]}
    assert is_detour(long, (37.5, x(0)), (37.5, x(200)))              # 직선 200 m인데 600 m를 걷는다
    assert not is_detour(long, (37.5, x(0)), (37.5, x(500)))


def test_with_underground_adds_station_to_exit_walk():
    from walkroute import underground_m, with_underground
    data, x = _walk3()
    station, gate = (37.5, x(-100)), Exit(37.5, x(0), "1")   # 역 가운데에서 출구까지 100 m
    out = parse_tmap_route(with_underground(data, station, gate, at_end=False))
    assert 325 < out.total_m < 335 and out.crossings[0].at_m > 195    # 역 안 100 m를 앞에 붙였다
    back = parse_tmap_route(with_underground(data, station, gate, at_end=True))
    assert 325 < back.total_m < 335 and back.crossings[0].at_m < 105  # 끝에 붙였다
    assert 99 < underground_m(station, gate) < 101 and underground_m(station, None) == 0


def test_unsignalized_only_when_every_nearby_row_says_no_signal():
    crossing = parse_tmap_route(ROUTE).crossings[0]
    assert unsignalized(crossing, [NO_SIGNAL])
    assert not unsignalized(crossing, [NO_SIGNAL, SIGNAL])   # 보행등 있는 줄이 곁에 있으면 0초로 보지 않는다
    assert not unsignalized(crossing, [])                    # 자료가 없으면 모른다
    assert not unsignalized(crossing, [FAR._replace(has_signal=False)])  # 멀리 있는 줄은 이 횡단보도가 아니다


def test_match_crossing_prefers_a_row_with_signal_times():
    crossing = parse_tmap_route(ROUTE).crossings[0]
    untimed = SIGNAL._replace(crosswalk_id="서울1", green_sec=None, red_sec=None, lat=SIGNAL.lat + 0.00001)
    near_untimed = SIGNAL._replace(lat=SIGNAL.lat + 0.0001)          # 시간이 적힌 줄이 조금 더 멀다
    assert match_crossing(crossing, [untimed, near_untimed]) == near_untimed
    assert match_crossing(crossing, [untimed]) == untimed


def _loop_route(kind_mid="11"):
    """출발점(37.5, 127.0)에서 남쪽 40 m → 동쪽 20 m → 북쪽 80 m(출발점 동쪽 20 m를 지난다) → 북쪽 40 m."""
    import math
    ky, kx = 110540.0, 111320.0 * math.cos(math.radians(37.5))
    pt = lambda y, x: [127.0 + x / kx, 37.5 + y / ky]   # noqa: E731
    line = lambda i, kind, m, *ps: {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [pt(*p) for p in ps]},  # noqa: E731
                                    "properties": {"index": i, "distance": m, "facilityType": kind}}
    return {"type": "FeatureCollection", "features": [
        line(0, "11", 60, (0, 0), (-40, 0), (-40, 20)),
        line(1, kind_mid, 80, (-40, 20), (40, 20)),
        line(2, "11", 40, (40, 20), (80, 20))]}


def test_trim_start_loop_walks_straight_out_instead_of_around():
    from walkroute import trim_start_loop
    data = _loop_route()
    trimmed = trim_start_loop(data, (37.5, 127.0))
    assert parse_tmap_route(data).total_m == pytest.approx(180)
    assert parse_tmap_route(trimmed).total_m == pytest.approx(100, abs=1)   # 곧게 20 m + 남은 80 m


def test_trim_start_loop_keeps_a_loop_that_crosses_a_road():
    from walkroute import trim_start_loop
    data = _loop_route(kind_mid="15")    # 돌아오는 길에 횡단보도: 곧게 이으면 무단횡단이다
    assert trim_start_loop(data, (37.5, 127.0)) is data
    data = _loop_route()
    assert trim_start_loop(data, (37.5 - 100 / 110540.0, 127.0)) is data   # 돌아오지 않는 길은 그대로


def test_intersection_for_uses_the_crosswalk_data_point_when_the_path_is_drawn_aside():
    # 2026-12-04 사당로 숭실대후문(2590): OSM 길은 같은 횡단보도를 교차로에서 56 m에 그렸다. 자료 줄(서울시 19356)은 28 m
    from walkroute import intersection_for
    back = Intersection("2590", "숭실대후문", 37.4950192, 126.9589124)
    row = CrosswalkInfo("서울06-0000019356", "사당로", 37.4949627, 126.9592172, 0.0, True, None, None)
    osm = Crossing(at_m=50, length_m=7, path=((37.494950, 126.959545), (37.494886, 126.959545)))
    assert intersection_for(osm, [back]) is None                       # 가운데 한 점만 보면 못 붙는다
    assert intersection_for(osm, [back], [row]) == back                # 자료 줄의 점으로 붙는다
    far_row = row._replace(lat=37.4946, lng=126.9600)                  # 자료 줄도 교차로에서 멀면 붙이지 않는다
    assert intersection_for(osm, [back], [far_row]) is None
    # 2026-12-05 같은 횡단보도의 전국 자료 줄(06-0000019356)이 더 가까이 있어도, 교차로에 붙는 서울시 줄로 붙는다
    national = CrosswalkInfo("06-0000019356", "사당로 46", 37.4946854, 126.9593032, 7.0, True, 22.0, 34.0)
    assert intersection_for(osm, [back], [national]) is None           # 전국 줄만 있으면 교차로에서 51 m라 못 붙는다
    assert intersection_for(osm, [back], [national, row]) == back


def _u_turn_walk():
    """동쪽 인도(y=0)를 x 0→100 m로 걷다가 횡단보도(20 m)로 길을 건너, 서쪽 인도(y=−20 m)를 x 100→40 m로 되돌아오는 길."""
    import math
    lat0, lng0 = 37.5, 127.0
    kx = 111320.0 * math.cos(math.radians(lat0))
    pt = lambda x, y: [lng0 + x / kx, lat0 + y / 110540.0]
    feat = lambda i, a, b, kind, d: {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [pt(*a), pt(*b)]},
                                     "properties": {"index": i, "distance": d, "facilityType": kind}}
    data = {"type": "FeatureCollection", "features": [
        feat(1, (0, 0), (100, 0), "11", 100), feat(3, (100, 0), (100, -20), "15", 20), feat(5, (100, -20), (40, -20), "11", 60)]}
    return data, (lambda x, y: (pt(x, y)[1], pt(x, y)[0]))


def test_walk_from_does_not_skip_the_crosswalk_when_gps_drifts_across_the_road():
    # 2026-12-04 상도로: 건너기 전인데 GPS가 맞은편으로 흔들려 맞은편 인도가 더 가까우면, 가장 가까운 점으로 자르면
    # 횡단보도가 빠졌다. 처음 가까이 든 구간(건너기 전 인도)에서 자른다
    from walkroute import walk_from
    data, at = _u_turn_walk()
    drift = parse_tmap_route(walk_from(data, at(60, -12)))     # 동쪽 인도에서 12 m, 서쪽 인도에서 8 m
    assert len(drift.crossings) == 1 and 115 < drift.total_m < 125   # 40 + 20 + 60 m
    crossed = parse_tmap_route(walk_from(data, at(60, -20)))   # 정말 건너 서쪽 인도에 있다 (동쪽 인도에서 20 m)
    assert crossed.crossings == () and 15 < crossed.total_m < 25
    at_curb = parse_tmap_route(walk_from(data, at(100, -3)))   # 횡단보도 앞 연석, 맞은편으로 3 m
    assert len(at_curb.crossings) == 1


def test_crosswalk_facing_another_way_is_not_this_crossing():
    # 큰길을 남북으로 건너는 길에, 바로 옆 골목 어귀를 동서로 건너는 "신호등 없음" 횡단보도를 붙이지 않는다 (2026-12-04 상도로62길)
    from walkroute import Crossing, match_crossing, unsignalized
    north_south = Crossing(0.0, 20.0, ((37.5, 127.0), (37.50018, 127.0)))
    side = CrosswalkInfo("06-1", "옆 골목", 37.50009, 127.00005, 6.0, False, None, None, axis_deg=95.0)
    assert unsignalized(north_south, [side]) is False                    # 모르는 횡단보도 (기다림 어림)
    assert unsignalized(north_south, [side._replace(axis_deg=5.0)]) is True   # 같은 쪽으로 건너면 그 줄을 쓴다
    assert unsignalized(north_south, [side._replace(axis_deg=None)]) is True  # 방향을 모르면 예전처럼
    signal = side._replace(has_signal=True, green_sec=20.0, red_sec=60.0)
    assert match_crossing(north_south, [signal]) is None
    assert match_crossing(north_south, [signal._replace(axis_deg=175.0)]) is not None


def test_short_crossing_without_signal_data_does_not_wait():
    # 좁은 건넘(12 m 이하)인데 자료가 있는 곳이고 둘레 30 m 안에 같은 방향 보행등 줄이 없으면 기다리지 않는다
    # (2026-12-05 숭실대 서쪽 단지 입구: OSM 횡단보도 점뿐인데 "신호를 알 수 없어요"로 어림 기다림을 더했다)
    from walkroute import short_free
    lat, lng = 37.4956475, 126.9553531
    short = Crossing(100.0, 10.0, ((lat, lng - 0.00005), (lat, lng + 0.00005)))
    far_row = CrosswalkInfo("x", "", lat + 0.0008, lng, 10.0, True, 20, 40)   # 90 m 북쪽: 자료가 있는 곳
    assert short_free(short, [far_row])
    assert not short_free(short, [])                                                    # 자료가 없는 곳은 모른다
    near_sig = CrosswalkInfo("y", "", lat + 0.0001, lng, 10.0, True, 20, 40)          # 11 m 곁 보행등 줄
    assert not short_free(short, [far_row, near_sig])
    long = Crossing(100.0, 20.0, ((lat, lng - 0.0001), (lat, lng + 0.0001)))
    assert not short_free(long, [far_row])                                              # 넓은 길은 그대로
