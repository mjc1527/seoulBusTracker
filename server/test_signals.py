import pytest

from runornot import Signal
from signals import (
    Intersection,
    crossing_direction,
    any_dropped,
    measure_pattern,
    names_for_crossing,
    nearest_intersection,
    parse_pedestrian,
    patterns_by_direction,
    pedestrian_readings,
    pick_for_crossing,
    relative_to,
    signal_for_crossing,
)

NOW = 1_795_900_000.0  # 지금 시각(에포크 초)으로 쓸 임의의 값


def row(status, tenths, age_sec=3.2, **more):
    """T Data 응답 한 줄의 모양을 본떠 만든다. 숭실대정문은 북쪽과 남쪽 보행 신호가 같은 값으로 온다."""
    data = {
        "itstId": "2589",
        "trsmUtcTime": (NOW - age_sec) * 1000,
        "ntPdsgStatNm": status, "ntPdsgRmdrCs": tenths,
        "stPdsgStatNm": status, "stPdsgRmdrCs": tenths,
        "etStsgStatNm": "protected-Movement-Allowed", "etStsgRmdrCs": 229,  # 차량 신호는 읽지 않는다
        "wtPdsgStatNm": None, "wtPdsgRmdrCs": None,                          # 값이 없는 방향
    }
    data.update(more)
    return data


# ---------------------------------------------------------------- 응답 한 줄 읽기
def test_parse_reads_red_green_and_flashing_green():
    # 남은 시간은 0.1초 단위로 온다. 575 → 57.5초
    red = parse_pedestrian(row("stop-And-Remain", 575), NOW)
    assert (red.is_green, red.remain_sec) == (False, 57.5)
    assert red.t == pytest.approx(NOW - 3.2)  # 값이 만들어진 시각
    # 초록과 깜빡이는 초록은 둘 다 초록이다. 남은 시간은 초록 전체가 끝날 때까지다.
    assert parse_pedestrian(row("protected-Movement-Allowed", 185), NOW).is_green is True
    assert parse_pedestrian(row("permissive-Movement-Allowed", 105), NOW).is_green is True


def test_parse_drops_stale_data():
    # 몇 달 전에 멈춘 교차로가 있었다. 60초보다 오래된 값은 버린다.
    assert parse_pedestrian(row("stop-And-Remain", 575, age_sec=61), NOW) is None
    assert parse_pedestrian(row("stop-And-Remain", 575, age_sec=59), NOW) is not None
    assert parse_pedestrian(row("stop-And-Remain", 575, age_sec=120), NOW, max_age_sec=200) is not None
    assert parse_pedestrian(row("stop-And-Remain", 575, trsmUtcTime=None), NOW) is None
    assert parse_pedestrian(row("stop-And-Remain", 575, trsmUtcTime=""), NOW) is None


def test_parse_drops_readings_about_to_change():
    # 색이 바뀌는 순간에 "빨강, 0.5초 남음"이 왔는데 실제로는 빨강이 막 켜져 34초가 남아 있었다. 이런 값은 믿지 않는다.
    assert parse_pedestrian(row("stop-And-Remain", 5), NOW) is None
    assert parse_pedestrian(row("stop-And-Remain", 19), NOW) is None
    assert parse_pedestrian(row("stop-And-Remain", 20), NOW) is not None
    assert parse_pedestrian(row("stop-And-Remain", 5), NOW, min_remain_sec=0) is not None


def test_parse_gives_up_when_directions_disagree():
    # 보행 신호가 방향마다 따로 도는 교차로는 어느 것이 내 횡단보도인지 아직 가릴 수 없다.
    other_color = row("stop-And-Remain", 575, stPdsgStatNm="protected-Movement-Allowed")
    other_time = row("stop-And-Remain", 575, stPdsgRmdrCs=300)
    assert parse_pedestrian(other_color, NOW) is None
    assert parse_pedestrian(other_time, NOW) is None
    # 1초쯤의 차이는 같은 신호로 본다.
    assert parse_pedestrian(row("stop-And-Remain", 575, stPdsgRmdrCs=565), NOW) is not None


def test_parse_handles_unusable_rows():
    assert parse_pedestrian(None, NOW) is None
    assert parse_pedestrian({}, NOW) is None
    assert parse_pedestrian({"trsmUtcTime": NOW * 1000}, NOW) is None  # 보행 신호가 없는 교차로
    assert parse_pedestrian(row("stop-And-Remain", "열"), NOW) is None
    assert parse_pedestrian(row(None, 575), NOW) is None


def test_readings_per_direction_and_unknown_marker():
    # 방향마다 따로 읽는다. 값이 없는 방향과 차량 신호는 들어가지 않는다.
    readings = pedestrian_readings(row("stop-And-Remain", 575, stPdsgStatNm="protected-Movement-Allowed", stPdsgRmdrCs=255), NOW)
    assert set(readings) == {"nt", "st"}
    assert (readings["nt"].is_green, readings["nt"].remain_sec) == (False, 57.5)
    assert (readings["st"].is_green, readings["st"].remain_sec) == (True, 25.5)
    # 남은 시간이 3600.1초로 오는 교차로가 있었다. 값이 아니라 "모른다"는 표시이므로 뺀다.
    assert pedestrian_readings(row("permissive-Movement-Allowed", 36001), NOW) == {}
    assert pedestrian_readings(row("stop-And-Remain", 575, age_sec=61), NOW) == {}


# ---------------------------------------------------------------- 내가 건너는 횡단보도의 방향 고르기
CENTER = (37.5, 127.0)
M_LAT = 1 / 110_540          # 북쪽으로 1 m
M_LNG = 1 / (111_320 * 0.7934)  # 동쪽으로 1 m (위도 37.5도)


def crossing(east_m, north_m, walk="ns", half=8):
    """교차로 가운데에서 (동 east_m, 북 north_m)에 있는 횡단보도. walk는 걷는 방향: "ns" 남북, "ew" 동서."""
    lat, lng = CENTER[0] + north_m * M_LAT, CENTER[1] + east_m * M_LNG
    if walk == "ns":
        return ((lat + half * M_LAT, lng), (lat - half * M_LAT, lng))
    return ((lat, lng - half * M_LNG), (lat, lng + half * M_LNG))


@pytest.mark.parametrize(
    "east_m, north_m, walk, expected",
    [
        (25, 0, "ns", "st"),    # 동쪽 갈래를 가로지르는 횡단보도 (남북으로 걷는다) → 남
        (-25, 0, "ns", "nt"),   # 서쪽 갈래 → 북
        (0, -25, "ew", "wt"),   # 남쪽 갈래 (동서로 걷는다) → 서
        (0, 25, "ew", "et"),    # 북쪽 갈래 → 동
        (25, 5, "ns", "st"),    # 조금 비켜 있어도 같은 갈래다
        (19, -13, "ns", "st"),  # 대방천사거리의 동쪽 갈래: 자리만 보면 남서지만, 남북으로 걷는 횡단보도라 남이다
        (-6, -28, "ew", "wt"),  # 같은 교차로의 남쪽 갈래
    ],
)
def test_crossing_direction_is_the_leg_turned_clockwise(east_m, north_m, walk, expected):
    assert crossing_direction(*CENTER, crossing(east_m, north_m, walk)) == expected


def test_crossing_direction_gives_up_when_unclear():
    assert crossing_direction(*CENTER, ()) is None
    # 교차로 가운데에 너무 가까우면 어느 갈래인지 가릴 수 없다.
    assert crossing_direction(*CENTER, crossing(2, 1, "ns")) is None
    # 동쪽 갈래에 있는데 동서로 걷는다 → 갈래를 가로지르는 횡단보도가 아니다. 갈래를 잘못 짚은 것이다.
    assert crossing_direction(*CENTER, crossing(25, 0, "ew")) is None


def test_crossing_direction_diagonal_legs():
    # 비스듬히 놓인 교차로: 북동쪽 갈래를 가로지르는 횡단보도 → 남동(se)
    lat, lng = CENTER[0] + 18 * M_LAT, CENTER[1] + 18 * M_LNG
    path = ((lat + 6 * M_LAT, lng - 6 * M_LNG), (lat - 6 * M_LAT, lng + 6 * M_LNG))
    assert crossing_direction(*CENTER, path) == "se"


def different(**codes):
    """방향마다 값이 다른 교차로의 응답. different(nt=("stop-And-Remain", 950), st=(...))"""
    data = {"itstId": "3082", "trsmUtcTime": (NOW - 3) * 1000}
    for code, (status, tenths) in codes.items():
        data[code + "PdsgStatNm"], data[code + "PdsgRmdrCs"] = status, tenths
    return data


def test_signal_for_crossing_picks_by_leg_when_directions_differ():
    # 노량진대성주유소에서 실제로 온 값의 모양: 북은 빨강 95초, 남은 초록 19초, 서는 빨강 25초
    data = different(nt=("stop-And-Remain", 954), st=("permissive-Movement-Allowed", 194), wt=("stop-And-Remain", 254))
    east = signal_for_crossing(data, NOW, *CENTER, crossing(25, 0, "ns"))
    west = signal_for_crossing(data, NOW, *CENTER, crossing(-25, 0, "ns"))
    south = signal_for_crossing(data, NOW, *CENTER, crossing(0, -25, "ew"))
    assert (east.is_green, east.remain_sec) == (True, 19.4)     # 동쪽 갈래 → 남
    assert (west.is_green, west.remain_sec) == (False, 95.4)    # 서쪽 갈래 → 북
    assert (south.is_green, south.remain_sec) == (False, 25.4)  # 남쪽 갈래 → 서
    # 북쪽 갈래의 신호(동)는 이 교차로에 없다. 가까운 방향도 없으므로 고르지 않는다.
    assert signal_for_crossing(data, NOW, *CENTER, crossing(0, 25, "ew")) is None
    # 어느 갈래인지 가릴 수 없으면 고르지 않는다.
    assert signal_for_crossing(data, NOW, *CENTER, crossing(1, 1, "ns")) is None


def test_signal_for_crossing_uses_the_single_signal_without_asking_where():
    # 값이 모두 같으면 신호가 하나다. 어디를 건너든 그 값이다. (숭실대정문)
    same = row("stop-And-Remain", 575)
    for path in (crossing(17, -5, "ns"), crossing(1, 1, "ns"), ()):
        signal = signal_for_crossing(same, NOW, *CENTER, path)
        assert (signal.is_green, signal.remain_sec) == (False, 57.5)
    assert signal_for_crossing(row("stop-And-Remain", 575, age_sec=90), NOW, *CENTER, crossing(17, -5)) is None


def test_signal_for_crossing_accepts_the_neighbouring_direction_name():
    # 비스듬한 교차로에서 이름이 한 칸 어긋나 있을 수 있다. 45도 안의 이름은 받아들인다.
    data = different(se=("stop-And-Remain", 381), nw=("stop-And-Remain", 91))
    signal = signal_for_crossing(data, NOW, *CENTER, crossing(25, 0, "ns"))  # 남(st)을 찾는데 남동(se)이 있다
    assert signal.remain_sec == 38.1


def test_signal_for_crossing_on_a_rotated_intersection():
    # 30도쯤 돌아앉은 교차로(명수대현대아파트)에서 실제로 온 이름은 "북"과 "서"였다.
    # 서쪽 갈래의 횡단보도: 여덟 방향으로 맞추면 "북동"이 되지만, 온 이름 가운데 가장 가까운 "북"을 쓴다.
    data = different(nt=("stop-And-Remain", 374), wt=("protected-Movement-Allowed", 274))
    lat, lng = CENTER[0] + 16 * M_LAT, CENTER[1] - 41 * M_LNG
    west_leg = ((lat - 14 * M_LAT, lng - 8 * M_LNG), (lat + 14 * M_LAT, lng + 8 * M_LNG))  # 북북동–남남서로 걷는다
    assert crossing_direction(*CENTER, west_leg) == "ne"
    assert signal_for_crossing(data, NOW, *CENTER, west_leg).remain_sec == 37.4
    # 남쪽 갈래의 횡단보도: 서북서–동남동으로 걷는다 → "서"
    lat, lng = CENTER[0] - 20 * M_LAT, CENTER[1] - 12 * M_LNG
    south_leg = ((lat - 7 * M_LAT, lng + 12 * M_LNG), (lat + 7 * M_LAT, lng - 12 * M_LNG))
    assert signal_for_crossing(data, NOW, *CENTER, south_leg).remain_sec == 27.4


def test_signal_for_crossing_in_the_middle_uses_the_walking_direction():
    # 교차로 가운데에 놓인 횡단보도는 갈래를 알 수 없다. 걷는 방향과 나란한 이름을 양쪽 다 찾아본다.
    middle_ns = crossing(1, 0, "ns")
    # 남북으로 걷는데 "남"과 "서"가 다른 값으로 온다 → 걷는 방향과 나란한 "남"을 쓴다.
    data = different(st=("stop-And-Remain", 433), wt=("protected-Movement-Allowed", 200))
    assert signal_for_crossing(data, NOW, *CENTER, middle_ns).remain_sec == 43.3
    # "북"과 "남"이 다른 값으로 오면 어느 쪽인지 알 수 없다.
    both = different(nt=("stop-And-Remain", 433), st=("protected-Movement-Allowed", 200))
    assert signal_for_crossing(both, NOW, *CENTER, middle_ns) is None


def test_relative_to_departure():
    # 출발하기 4초 전에 만들어진 값이면 t가 −4다.
    signal = Signal(NOW - 4, False, 20)
    assert relative_to(signal, NOW) == Signal(-4, False, 20)


# ---------------------------------------------------------------- 되풀이되는 모양 재기
def at(t, is_green, remain):
    return Signal(t, is_green, remain)


def test_measure_pattern_simple_cycle():
    # 초록 30초, 빨강 60초가 되풀이된다. 색마다 한 번씩 받았다.
    # 끝나는 시각: 빨강 20 → 초록 50 → 빨강 110 → 초록 140 → 빨강 200
    samples = [at(0, False, 20), at(25, True, 25), at(60, False, 50), at(115, True, 25), at(150, False, 50)]
    assert measure_pattern(samples) == ((30, 60),)


def test_measure_pattern_two_different_reds():
    # 숭실대정문에서 2026-11-29에 실제로 잰 길이다. 빨강 62 → 초록 22 → 빨강 34.5 → 초록 21.5 → 빨강 62.1
    # 4개마다 되풀이되므로 한 바퀴는 (초록 22, 빨강 34.5), (초록 21.5, 빨강 62)이다.
    samples = [
        at(0, True, 18.6),        # 초록이 18.6에 끝난다
        at(23, False, 57.6),      # 빨강이 80.6에 끝난다 → 62.0초
        at(84, True, 18.6),       # 초록이 102.6에 끝난다 → 22.0초
        at(107.8, False, 29.3),   # 빨강이 137.1에 끝난다 → 34.5초
        at(141.9, True, 16.7),    # 초록이 158.6에 끝난다 → 21.5초
        at(162.1, False, 58.6),   # 빨강이 220.7에 끝난다 → 62.1초
    ]
    pattern = measure_pattern(samples)
    assert len(pattern) == 2
    assert pattern[0] == pytest.approx((22.0, 34.5))
    assert pattern[1] == pytest.approx((21.5, 62.05))


def test_measure_pattern_uses_the_last_reading_of_each_color_in_any_order():
    samples = [at(150, False, 50), at(60, False, 50), at(25, True, 25), at(0, False, 20), at(115, True, 25),
               at(40, True, 10.5)]  # 같은 초록에서 한 번 더 받았다. 뒤의 값을 쓴다 → 초록이 50.5에 끝난다
    pattern = measure_pattern(samples)
    assert len(pattern) == 1
    assert pattern[0] == pytest.approx((30.25, 59.75))  # 초록이 한 번은 30초, 한 번은 30.5초로 재졌다 → 평균


def test_measure_pattern_needs_to_see_it_repeat():
    assert measure_pattern([]) is None
    assert measure_pattern([at(0, False, 20)]) is None
    # 초록과 빨강을 한 번씩만 봤다. 이것이 되풀이되는지는 아직 모른다.
    assert measure_pattern([at(0, False, 20), at(25, True, 25), at(60, False, 50)]) is None
    # 끝나는 시각이 거꾸로 가면(색을 건너뛰었거나 값이 이상하면) 재지 않는다.
    assert measure_pattern([at(0, False, 100), at(25, True, 25), at(60, False, 50), at(115, True, 25)]) is None


# ---------------------------------------------------------------- 횡단보도와 교차로 잇기
def test_nearest_intersection():
    gate = Intersection("2589", "숭실대정문", 37.4953501, 126.9566382)
    back = Intersection("2590", "숭실대후문", 37.4950192, 126.9589124)
    # 사당로를 건너는 자리(TMAP이 알려 준 횡단보도의 가운데)에서 숭실대정문은 약 18 m다.
    assert nearest_intersection(37.49531, 126.956835, [back, gate]) == gate
    assert nearest_intersection(37.49531, 126.956835, [back]) is None       # 후문은 180 m쯤 떨어져 있다
    assert nearest_intersection(37.49531, 126.956835, [gate], max_m=10) is None
    assert nearest_intersection(37.49531, 126.956835, []) is None


def test_pick_for_crossing_also_tells_the_direction_name():
    data = different(nt=("stop-And-Remain", 954), st=("permissive-Movement-Allowed", 194), wt=("stop-And-Remain", 254))
    code, signal = pick_for_crossing(data, NOW, *CENTER, crossing(25, 0, "ns"))
    assert code == "st" and signal.remain_sec == 19.4
    # 값이 모두 같으면 어느 이름이든 같은 신호다. 온 이름 가운데 하나를 돌려준다.
    code, signal = pick_for_crossing(row("stop-And-Remain", 575), NOW, *CENTER, crossing(17, -5, "ns"))
    assert code in ("nt", "st") and signal.remain_sec == 57.5
    assert pick_for_crossing(data, NOW, *CENTER, crossing(1, 1, "ns")) is None


# ---------------------------------------------------------------- 여러 번 받은 응답에서 방향마다 모양 재기
def test_patterns_by_direction_measures_each_name_separately():
    # 초록 30·빨강 60이 되풀이되는 북쪽 신호와, 그보다 20초 늦게 도는 서쪽 신호를 5초 간격으로 4분 받았다고 하자.
    def reading(t, shift):
        position = (t - shift) % 90
        return ("protected-Movement-Allowed", round((30 - position) * 10)) if position < 30 else \
               ("stop-And-Remain", round((90 - position) * 10))

    received = []
    for step in range(48):
        t = step * 5.0
        north, west = reading(t, 0), reading(t, 20)
        received.append((NOW + t + 3, {"trsmUtcTime": (NOW + t) * 1000,
                                       "ntPdsgStatNm": north[0], "ntPdsgRmdrCs": north[1],
                                       "wtPdsgStatNm": west[0], "wtPdsgRmdrCs": west[1]}))
    patterns = patterns_by_direction(received)
    assert set(patterns) == {"nt", "wt"}
    assert patterns["nt"][0] == pytest.approx((30, 60))
    assert patterns["wt"][0] == pytest.approx((30, 60))
    # 멈춘 자료만 받았으면 아무것도 재지 못한다.
    stale = [(NOW + 1000 + i * 5, r) for i, (_, r) in enumerate(received)]
    assert patterns_by_direction(stale) == {}
    assert patterns_by_direction([]) == {}


# ---------------------------------------------------------------- 버려진 방향이 있을 때
def test_pick_does_not_use_another_direction_when_mine_was_dropped():
    # 동쪽 갈래의 횡단보도(이름은 "남")를 건넌다. 남의 값은 0.5초 남아 버려지고 북의 값만 남았다.
    # 남은 값이 하나뿐이라고 "신호가 하나인 교차로"로 보면 북의 신호를 쓰게 된다. 그러지 않는다.
    data = different(nt=("stop-And-Remain", 400), st=("stop-And-Remain", 5))
    assert pick_for_crossing(data, NOW, *CENTER, crossing(25, 0, "ns")) is None
    assert signal_for_crossing(data, NOW, *CENTER, crossing(25, 0, "ns")) is None
    assert parse_pedestrian(data, NOW) is None
    assert any_dropped(data, NOW) is True
    # 버려진 것이 내 방향이 아니면(서쪽 갈래 → "북") 그대로 쓴다.
    assert pick_for_crossing(data, NOW, *CENTER, crossing(-25, 0, "ns"))[0] == "nt"
    # 둘 다 쓸 수 있으면 버려진 것이 없다.
    fine = different(nt=("stop-And-Remain", 400), st=("stop-And-Remain", 300))
    assert any_dropped(fine, NOW) is False
    assert pick_for_crossing(fine, NOW, *CENTER, crossing(25, 0, "ns"))[0] == "st"


def test_single_signal_intersection_dropped_together():
    # 신호가 하나인 교차로는 색이 바뀔 때 모든 방향이 함께 버려진다. 고를 것이 없다.
    assert pick_for_crossing(row("stop-And-Remain", 5), NOW, *CENTER, crossing(17, -5, "ns")) is None
    assert any_dropped(row("stop-And-Remain", 5), NOW) is True
    assert any_dropped(row("stop-And-Remain", 575), NOW) is False


def test_names_for_crossing_without_live_values():
    # 실시간 값이 없어도, 재 둔 방향 이름들 가운데 이 횡단보도의 것을 고를 수 있다.
    assert names_for_crossing(["nt", "st", "wt"], *CENTER, crossing(25, 0, "ns")) == ["st"]
    assert names_for_crossing(["nt", "st", "wt"], *CENTER, crossing(0, -25, "ew")) == ["wt"]
    assert names_for_crossing(["nt", "st"], *CENTER, crossing(0, -25, "ew")) == []     # 맞는 이름이 없다
    assert names_for_crossing([], *CENTER, crossing(25, 0, "ns")) == []
    assert names_for_crossing(["nt", "이상한이름"], *CENTER, crossing(-25, 0, "ns")) == ["nt"]
    # 교차로 가운데의 횡단보도는 걷는 방향의 양쪽이 다 나올 수 있다.
    assert sorted(names_for_crossing(["nt", "st", "wt"], *CENTER, crossing(1, 0, "ns"))) == ["nt", "st"]
