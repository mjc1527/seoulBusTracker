import pytest

from runornot import (
    SPEEDS_MPS,
    Crosswalk,
    Signal,
    decide,
    detail_parts,
    find_stop,
    headline,
    manhattan_m,
    message,
    parse_stops,
    pick_time,
    time_to_stop,
    times_by_speed,
    wait_at_arrival,
    wait_range_at_arrival,
    wait_range_in_pattern,
)

# 노선정보조회(getStaionByRoute)의 실제 응답에서 753번의 세 줄을 가져왔다. (2026-11-28에 받음)
# 순서를 일부러 섞어 두었다.
ITEMS = [
    {"seq": "53", "station": "119000073", "arsId": "20166", "stationNm": "숭실대입구역",
     "gpsX": "126.9537334982", "gpsY": "37.4964614208", "fullSectDist": "386",
     "direction": "구산동", "sectSpd": "65"},
    {"seq": "51", "station": "119000076", "arsId": "20169", "stationNm": "숭실대중문앞",
     "gpsX": "126.957055", "gpsY": "37.49515", "fullSectDist": "448",
     "direction": "상도동", "sectSpd": "36"},
    {"seq": "52", "station": "119000077", "arsId": "20170", "stationNm": "숭실대중문앞",
     "gpsX": "126.9572808442", "gpsY": "37.4953183557", "fullSectDist": "642",
     "direction": "상도동", "sectSpd": "4"},
]


# ---------------------------------------------------------------- 1. 정류소 목록
def test_parse_stops_sorts_by_seq_and_converts_numbers():
    stops = parse_stops(ITEMS)
    assert [s.seq for s in stops] == [51, 52, 53]
    first = stops[0]
    assert first.name == "숭실대중문앞"
    assert first.lat == pytest.approx(37.49515)
    assert first.lng == pytest.approx(126.957055)
    assert first.dist_m == 448
    assert first.speed_kmh == 36


def test_find_stop_tells_same_name_stops_apart_by_id():
    # 이름이 같은 "숭실대중문앞"이 둘 있다. ID로 찾으면 서로 다른 정류소가 나온다.
    stops = parse_stops(ITEMS)
    assert find_stop(stops, "119000076").ars_id == "20169"
    assert find_stop(stops, "119000077").ars_id == "20170"
    assert find_stop(stops, "000000000") is None


def test_parse_stops_skips_broken_rows_and_keeps_the_rest():
    # 항목이 빠진 줄, 숫자가 아닌 줄, 좌표가 범위 밖인 줄은 건너뛰고 나머지는 그대로 쓴다.
    broken = [
        {"seq": "54"},                                   # 항목이 빠졌다
        dict(ITEMS[0], seq="55", gpsY="위도"),            # 숫자가 아니다
        dict(ITEMS[0], seq="56", gpsY="137.5"),          # 위도가 90을 넘는다
        dict(ITEMS[0], seq="57", sectSpd="nan"),         # 수가 아닌 값
    ]
    assert [s.seq for s in parse_stops(ITEMS + broken)] == [51, 52, 53]
    assert parse_stops([]) == []


# ---------------------------------------------------------------- 7·8. 걷는 쪽
def test_manhattan_is_sum_of_north_south_and_east_west():
    # 북쪽으로 0.001도(약 111 m), 동쪽으로 0.001도(위도 37.5도에서 약 88 m)
    d = manhattan_m(37.5, 127.0, 37.501, 127.001)
    assert d == pytest.approx(111.2 + 88.2, abs=0.5)
    # 한 방향으로만 가면 직선 거리와 같다.
    assert manhattan_m(37.5, 127.0, 37.501, 127.0) == pytest.approx(111.2, abs=0.1)


# 초록 30초, 빨강 60초를 되풀이하는 신호로 확인한다.
@pytest.mark.parametrize(
    "is_green, remain, after, expected",
    [
        (True, 10, 5, 0),    # 초록이 10초 남았고 5초 뒤에 닿는다 → 아직 초록
        (True, 10, 10, 60),  # 닿는 순간 빨강이 켜진다 → 빨강 60초를 다 기다린다
        (True, 10, 40, 30),  # 빨강이 켜지고 30초 지났다 → 30초 남았다
        (True, 10, 70, 0),   # 빨강 60초가 끝나고 다시 초록이 켜지는 순간
        (False, 20, 5, 15),  # 빨강이 20초 남았고 5초 뒤에 닿는다 → 15초 기다린다
        (False, 20, 20, 0),  # 닿는 순간 초록이 켜진다
        (False, 20, 95, 15), # 한 주기(90초)가 더 지나도 같은 위치다
    ],
)
def test_wait_at_arrival(is_green, remain, after, expected):
    assert wait_at_arrival(is_green, remain, green_sec=30, red_sec=60, after_sec=after) == expected


def test_wait_at_arrival_needs_enough_green_to_cross():
    # 초록이 10초 남았고 5초 뒤에 닿는다 → 닿았을 때 초록이 5초 남아 있다.
    # 건너는 데 4초면 건넌다. 6초면 못 건너고, 남은 초록 5초 + 빨강 60초를 기다린다.
    assert wait_at_arrival(True, 10, 30, 60, after_sec=5, need_green_sec=4) == 0
    assert wait_at_arrival(True, 10, 30, 60, after_sec=5, need_green_sec=6) == 65
    # 건너는 데 초록 시간(30초)보다 오래 걸리는 사람도 초록이 켜지는 순간에 닿으면 건넌다고 본다.
    assert wait_at_arrival(False, 20, 30, 60, after_sec=20, need_green_sec=40) == 0


def test_wait_at_arrival_tolerates_remaining_time_longer_than_the_phase():
    # 자료에는 빨강이 60초인데 실시간이 "빨강 75초 남음"이라고 하면, 빨강이 막 켜진 것으로 본다(60초 남음).
    assert wait_at_arrival(False, 75, 30, 60, after_sec=10) == 50
    # 음수로 온 남은 시간은 0으로 본다. 초록이 막 끝난 것이므로 빨강 60초를 기다린다.
    assert wait_at_arrival(True, -3, 30, 60, after_sec=0) == 60


def test_wait_at_arrival_rejects_impossible_cycle():
    with pytest.raises(ValueError):
        wait_at_arrival(True, 10, green_sec=0, red_sec=0, after_sec=5)
    with pytest.raises(ValueError):
        wait_at_arrival(True, 10, green_sec=30, red_sec=-1, after_sec=5)


def test_wait_range_sees_the_worst_moment_between_the_ends():
    # 빨강이 20초 남았을 때 찍힌 신호(위치 70). 10초 뒤 ~ 60초 뒤 사이에 닿는다.
    # 양 끝만 보면 10초 뒤는 위치 80(10초 대기), 60초 뒤는 위치 40(50초 대기)이다.
    # 하지만 그 사이에 초록이 켜졌다 꺼진다. 가장 좋을 때는 0초, 가장 나쁠 때는 빨강이 막 켜진 60초다.
    assert wait_range_at_arrival(False, 20, 30, 60, 10, 60) == (0, 60)


def test_wait_range_without_a_change_between_the_ends():
    # 5초 뒤 ~ 15초 뒤: 위치 75 ~ 85, 계속 빨강이다. 늦게 닿을수록 덜 기다린다.
    assert wait_range_at_arrival(False, 20, 30, 60, 5, 15) == (5, 15)
    # 범위의 폭이 0이면 wait_at_arrival과 같다.
    assert wait_range_at_arrival(False, 20, 30, 60, 5, 5) == (15, 15)
    # 한 주기보다 넓은 범위면 무엇이든 될 수 있다.
    assert wait_range_at_arrival(False, 20, 30, 60, 0, 200) == (0, 60)
    with pytest.raises(ValueError):
        wait_range_at_arrival(False, 20, 30, 60, 15, 5)


# ---------------------------------------------------------------- 빨강의 길이가 번갈아 달라지는 신호
# 숭실대정문의 보행 신호를 2026-11-29에 재 본 값이다. 초록 22초, 빨강 62초, 초록 22초, 빨강 34.5초가 한 바퀴(140.5초)다.
TWO_REDS = ((22, 62), (22, 34.5))


def test_pattern_knows_which_red_when_the_remaining_time_is_long():
    # "빨강, 50초 남음"은 긴 빨강(62초)일 수밖에 없다. 짧은 빨강은 34.5초뿐이다.
    # 10초 뒤에 닿으면 40초 기다린다. 60초 뒤에 닿으면 초록이 켜진 지 10초 → 기다리지 않는다.
    assert wait_range_in_pattern(False, 50, TWO_REDS, 10, 10) == (40, 40)
    assert wait_range_in_pattern(False, 50, TWO_REDS, 60, 60) == (0, 0)


def test_pattern_gives_a_range_when_the_reading_fits_two_places():
    # "빨강, 20초 남음"은 긴 빨강의 끝일 수도, 짧은 빨강의 끝일 수도 있다.
    # 50초 뒤에 닿으면 초록 22초는 지났고 그다음 빨강이 켜진 지 8초다.
    # 그 빨강이 짧은 것(34.5초)이면 26.5초, 긴 것(62초)이면 54초를 기다린다.
    assert wait_range_in_pattern(False, 20, TWO_REDS, 50, 50) == (26.5, 54)
    # 초록일 때도 마찬가지다. 초록이 5초 남았을 때 10초 뒤에 닿으면 빨강이 켜진 지 5초 → 57초 또는 29.5초.
    assert wait_range_in_pattern(True, 5, TWO_REDS, 10, 10) == (29.5, 57)
    # 어느 쪽이든 초록인 순간에 닿으면 범위가 생기지 않는다.
    assert wait_range_in_pattern(False, 20, TWO_REDS, 25, 25) == (0, 0)


def test_pattern_with_one_pair_matches_the_simple_function():
    for after in (0, 5, 10, 33, 70, 95):
        assert wait_range_in_pattern(False, 20, ((30, 60),), after, after) == (
            wait_at_arrival(False, 20, 30, 60, after), wait_at_arrival(False, 20, 30, 60, after))


def test_pattern_rejects_impossible_values():
    for bad in ((), ((0, 60),), ((30, -1),), ((30, 60), (None, 20))):
        with pytest.raises(ValueError):
            wait_range_in_pattern(True, 10, bad, 5, 5)


def test_time_to_stop_uses_the_measured_pattern():
    # 120 m 앞의 횡단보도에 100초 뒤에 닿는다. 출발할 때 "빨강, 50초 남음"(긴 빨강)이었다.
    # 50초 뒤 초록 22초, 그다음 짧은 빨강 34.5초가 켜진 지 28초 → 6.5초 기다린다.
    crosswalk = Crosswalk(at_m=120, green_sec=22, red_sec=34, signal=Signal(0, False, 50), pattern=TWO_REDS)
    assert time_to_stop(240, 1.2, crosswalks=[crosswalk]) == (206.5, 206.5)
    # 모양을 모르고 자료의 한 쌍(초록 22초, 빨강 34초)만 믿으면 "빨강 50초"를 설명하지 못해 다른 답이 나온다.
    simple = crosswalk._replace(pattern=None)
    assert time_to_stop(240, 1.2, crosswalks=[simple]) != (206.5, 206.5)


def test_time_to_stop_without_signal_uses_the_longest_red():
    # 실시간 신호가 없으면 가장 긴 빨강(62초)까지 기다릴 수 있다고 본다.
    crosswalk = Crosswalk(at_m=120, green_sec=22, red_sec=34, pattern=TWO_REDS)
    assert time_to_stop(240, 1.2, crosswalks=[crosswalk]) == (200, 262)


def test_time_to_stop_without_crosswalk_is_exit_plus_walk():
    # 240 m를 1.2 m/s로 걸으면 200초. 건물을 나오는 데 40초.
    assert time_to_stop(240, 1.2, exit_sec=40) == (240, 240)


def test_time_to_stop_adds_zero_to_red_when_signal_unknown():
    # 실시간 신호가 없는 횡단보도(빨강 50초): 0초 ~ 50초를 더한다.
    crosswalk = Crosswalk(at_m=120, green_sec=30, red_sec=50)
    assert time_to_stop(240, 1.2, crosswalks=[crosswalk]) == (200, 250)


def test_time_to_stop_uses_realtime_signal():
    # 120 m 앞의 횡단보도에 100초 뒤에 닿는다. 출발할 때 빨강이 20초 남았다.
    # 위치 70에서 100초 → 170 % 90 = 80 (빨강) → 10초 기다린다.
    crosswalk = Crosswalk(at_m=120, green_sec=30, red_sec=60, signal=Signal(0, False, 20))
    assert time_to_stop(240, 1.2, crosswalks=[crosswalk]) == (210, 210)
    # 같은 길을 2.4 m/s로 뛰면 50초 뒤에 닿는다. 위치 120 % 90 = 30 (빨강이 막 켜짐) → 60초 기다린다.
    assert time_to_stop(240, 2.4, crosswalks=[crosswalk]) == (160, 160)


def test_time_to_stop_counts_exit_time_before_the_crosswalk():
    # 건물을 나오는 30초도 횡단보도에 닿는 시각에 들어간다. 130초 뒤 → 위치 200 % 90 = 20 (초록) → 0초
    crosswalk = Crosswalk(at_m=120, green_sec=30, red_sec=60, signal=Signal(0, False, 20))
    assert time_to_stop(240, 1.2, exit_sec=30, crosswalks=[crosswalk]) == (230, 230)


def test_time_to_stop_waits_when_green_is_too_short_to_cross():
    # 출발할 때 초록이 20초 남았다(위치 10). 100초 뒤에 닿으면 위치 110 % 90 = 20 → 초록이 10초 남았다.
    # 건너는 시간은 걷는 속도가 아니라 뛰는 속도(2.2 m/s)로 구한다. 걸어가던 사람도 뛰어서 건넌다고 본다.
    # 길이 18 m: 뛰면 약 8.2초 → 10초 안에 건넌다 → 기다리지 않는다. (걷는 속도라면 15초라 못 건넜다)
    short = Crosswalk(at_m=120, green_sec=30, red_sec=60, signal=Signal(0, True, 20), length_m=18)
    assert time_to_stop(240, 1.2, crosswalks=[short]) == (200, 200)
    # 길이 24 m: 뛰어도 약 10.9초 → 10초로는 모자란다 → 남은 초록 10초 + 빨강 60초를 기다린다.
    long = Crosswalk(at_m=120, green_sec=30, red_sec=60, signal=Signal(0, True, 20), length_m=24)
    assert time_to_stop(240, 1.2, crosswalks=[long]) == (270, 270)
    # 건너는 속도를 따로 주면 그 값을 쓴다. 3 m/s면 24 m를 8초에 건넌다.
    assert time_to_stop(240, 1.2, crosswalks=[long], cross_speed_mps=3) == (200, 200)


def test_time_to_stop_crosses_at_own_speed_when_faster_than_running():
    # 전속력(3.5 m/s)으로 가는 사람은 건널 때도 그 속도다.
    # 280 m 앞의 횡단보도에 80초 뒤에 닿는다. 위치 10 + 80 = 90 → 0 (초록이 막 켜짐). 초록 30초.
    # 길이 98 m는 3.5 m/s로 28초 → 건넌다. 뛰는 속도(2.2 m/s)였다면 44.5초라 초록 시간으로 맞춰졌을 것이다.
    crosswalk = Crosswalk(at_m=280, green_sec=30, red_sec=60, signal=Signal(0, True, 20), length_m=98)
    assert time_to_stop(350, 3.5, crosswalks=[crosswalk]) == (100, 100)


def test_time_to_stop_unknown_signal_adds_crossing_time_to_worst_case():
    # 실시간 신호가 없는 횡단보도(빨강 50초, 길이 11 m): 뛰어서 건너는 데 5초 → 0초 ~ 55초를 더한다.
    crosswalk = Crosswalk(at_m=120, green_sec=30, red_sec=50, length_m=11)
    low, high = time_to_stop(240, 1.2, crosswalks=[crosswalk])
    assert low == 200
    assert high == pytest.approx(255)


def test_time_to_stop_uses_the_time_the_signal_was_stamped():
    # 실시간 응답은 몇 초 전에 찍힌 값이다. 출발 5초 전(t = −5)에 "빨강 20초 남음"이었다면
    # 출발할 때는 15초 남은 것이다. 100초 뒤에 닿으면 위치 (70 + 105) % 90 = 85 → 5초 기다린다.
    crosswalk = Crosswalk(at_m=120, green_sec=30, red_sec=60, signal=Signal(-5, False, 20))
    assert time_to_stop(240, 1.2, crosswalks=[crosswalk]) == (205, 205)


def test_time_to_stop_unknown_crosswalk_before_a_realtime_one():
    # 첫 횡단보도(60 m 앞)는 신호를 모른다: 0 ~ 50초.
    # 그래서 둘째 횡단보도(120 m 앞)에는 100초 뒤 ~ 150초 뒤 사이에 닿는다.
    # 둘째의 신호는 위치 70에서 찍혔다 → 닿는 위치는 80부터 50초 동안. 그 사이에 초록이 켜졌다 꺼진다 → 0 ~ 60초.
    first = Crosswalk(at_m=60, green_sec=30, red_sec=50)
    second = Crosswalk(at_m=120, green_sec=30, red_sec=60, signal=Signal(0, False, 20))
    assert time_to_stop(240, 1.2, crosswalks=[second, first]) == (200, 310)


def test_time_to_stop_rejects_values_it_cannot_compute():
    with pytest.raises(ValueError):
        time_to_stop(240, 0)                      # 속도 0
    with pytest.raises(ValueError):
        time_to_stop(-1, 1.2)                     # 음수 거리
    with pytest.raises(ValueError):
        time_to_stop(240, 1.2, exit_sec=-5)       # 음수 시간
    with pytest.raises(ValueError):
        time_to_stop(240, 1.2, cross_speed_mps=0)
    with pytest.raises(ValueError):               # 실시간 신호가 있는데 초록 시간이 0이면 계산할 수 없다
        time_to_stop(240, 1.2, crosswalks=[Crosswalk(120, 0, 60, signal=Signal(0, True, 5))])


def test_times_by_speed_gives_one_time_per_speed():
    # 횡단보도가 없으면 거리 ÷ 속도다. 설정값의 속도 셋을 그대로 쓴다.
    times = times_by_speed(231)
    assert set(times) == {"walk", "run", "sprint"}
    assert times["walk"] == pytest.approx(231 / SPEEDS_MPS["walk"])
    assert times["run"] == pytest.approx(231 / SPEEDS_MPS["run"])
    assert times["sprint"] == pytest.approx(231 / SPEEDS_MPS["sprint"])
    assert times["walk"] > times["run"] > times["sprint"]


def test_times_by_speed_follows_the_policy():
    # 신호를 모르는 횡단보도(빨강 50초)가 있으면 방식에 따라 값이 달라진다.
    crosswalk = Crosswalk(at_m=120, green_sec=30, red_sec=50)
    worst = times_by_speed(240, crosswalks=[crosswalk], policy="worst")
    middle = times_by_speed(240, crosswalks=[crosswalk], policy="middle")
    assert worst["walk"] == pytest.approx(250)
    assert middle["walk"] == pytest.approx(225)
    # 방식을 주지 않으면 설정값(지금은 가장 길 때)을 따른다.
    assert times_by_speed(240, crosswalks=[crosswalk]) == worst


def test_settings_are_read_when_called(monkeypatch):
    # 설정값을 바꾸면 다시 불러올 필요 없이 바로 따른다. 시연 뒤에 값을 고치기 쉽게 하려는 것이다.
    import runornot

    crosswalk = Crosswalk(at_m=120, green_sec=30, red_sec=50)
    monkeypatch.setattr(runornot, "WAIT_POLICY", "middle")
    assert times_by_speed(240, crosswalks=[crosswalk])["walk"] == pytest.approx(225)
    monkeypatch.setattr(runornot, "MARGIN_SEC", 0)
    assert decide(300, {"walk": 300, "run": 160, "sprint": 100}) == "walk"
    monkeypatch.setattr(runornot, "LAST_SECTION_EXTRA_SEC", 0)
    assert decide(300, {"walk": 300, "run": 160, "sprint": 100}, in_last_section=True) == "walk"


def test_pick_time_chooses_one_value_from_the_range():
    assert pick_time((200, 250)) == 250             # 따로 정하지 않으면 가장 길 때
    assert pick_time((200, 250), "worst") == 250
    assert pick_time((200, 250), "middle") == 225
    with pytest.raises(ValueError):
        pick_time((200, 250), "best")


# ---------------------------------------------------------------- 9·10. 판정과 알리는 말
MY_SEC = {"walk": 300, "run": 160, "sprint": 100}


@pytest.mark.parametrize(
    "bus_eta, expected",
    [
        (400, "walk"),    # 걸어도 300초 → 370초 안에 닿으면 된다
        (330, "walk"),    # 딱 맞는 경우도 탈 수 있다고 본다 (300 <= 330 - 30)
        (329, "run"),     # 1초 모자라면 한 칸 빠른 속도
        (190, "run"),
        (150, "sprint"),
        (120, "miss"),    # 전속력 100초 > 120 - 30
    ],
)
def test_decide_picks_first_speed_that_beats_the_bus(bus_eta, expected):
    assert decide(bus_eta, MY_SEC, margin_sec=30) == expected


def test_decide_margin_makes_the_answer_stricter():
    assert decide(310, MY_SEC, margin_sec=0) == "walk"
    assert decide(310, MY_SEC, margin_sec=30) == "run"


def test_decide_refuses_when_bus_time_is_unknown():
    # 버스가 언제 올지 모르는데 "못 탑니다"라고 답하면 틀린 말이 된다. 모른다는 것을 알린다.
    for unknown in (None, float("nan"), "190"):
        with pytest.raises(ValueError):
            decide(unknown, MY_SEC)


def test_headline_tells_what_to_do():
    # 급할 때 빨리 읽히도록, 설명이 아니라 무엇을 하라는 말로 쓴다.
    assert [headline(a) for a in ("walk", "run", "sprint")] == ["걸으세요", "뛰세요", "전속력으로 달리세요"]
    # 할 일이 같은 답은 한마디도 같다. 그 아래의 말로 가린다.
    assert headline("tight") == headline("sprint")
    assert headline("unlikely") == headline("miss") == "다음 버스를 타세요"
    assert headline("unknown") == "버스 정보가 없어요"


def test_detail_tells_when_the_buses_come():
    # 걸어도 될 때는 탈 버스만 말한다.
    assert detail_parts("walk", next_bus_sec=2400, bus_eta_sec=1186) == ["버스 19분 뒤"]
    assert detail_parts("walk", bus_eta_sec=45) == ["버스 곧 도착"]
    # 뛰어야 할 때는 다음 버스도 말한다. 뛸지 기다릴지를 고를 수 있게.
    assert detail_parts("run", next_bus_sec=540, bus_eta_sec=200) == ["버스 3분 뒤", "다음 버스 9분 뒤"]
    assert detail_parts("sprint", 599, 130) == ["버스 2분 뒤", "다음 버스 9분 뒤"]
    # 아슬아슬할 때와 어려울 때는 이번 버스가 언제 오는지와 그 까닭을 같이 말한다.
    assert detail_parts("tight", 540, 50) == ["버스 곧 도착", "놓칠 수도 있어요", "다음 버스 9분 뒤"]
    assert detail_parts("unlikely", 540, 70) == ["버스 1분 뒤", "이번 버스는 어려워요", "다음 버스 9분 뒤"]
    # 못 탈 때는 다음 버스만 말한다.
    assert detail_parts("miss", 540, 20) == ["다음 버스 9분 뒤"]
    assert detail_parts("unknown") == ["잠시 뒤에 다시 눌러 주세요"]


def test_detail_leaves_out_a_time_it_does_not_know():
    assert detail_parts("walk", next_bus_sec=540) == []
    assert detail_parts("run", -30, float("nan")) == []
    assert detail_parts("run", None, 200) == ["버스 3분 뒤"]
    assert detail_parts("miss") == []
    assert detail_parts("tight") == ["놓칠 수도 있어요"]


def test_message_joins_the_headline_and_the_detail_for_speech():
    # 소리는 문장으로 말한다 (2026-12-02 사용자 요청: "몇 분 뒤 도착합니다")
    assert message("walk", next_bus_sec=2400, bus_eta_sec=1186) == "걸으세요. 버스는 19분 뒤 도착합니다."
    assert message("run", 540, 200) == "뛰세요. 버스는 3분 뒤 도착합니다. 다음 버스는 9분 뒤 도착합니다."
    assert message("tight", 540, 50) == ("전속력으로 달리세요. 버스가 곧 도착합니다. 놓칠 수도 있습니다. "
                                         "다음 버스는 9분 뒤 도착합니다.")
    assert message("miss") == "다음 버스를 타세요."
    assert message("unknown") == "버스 정보가 없어요. 잠시 뒤에 다시 눌러 주세요."


def test_decide_is_careful_both_ways_when_the_bus_is_in_the_last_section():
    my_sec = {"walk": 120, "run": 70, "sprint": 45}
    # 버스가 내 정류소의 바로 앞 구간에 있으면 "탈 수 있다"에 여유를 30초 더 둔다. (여유 30 + 30 = 60초)
    assert decide(180, my_sec) == "walk"
    assert decide(180, my_sec, in_last_section=True) == "walk"      # 120 <= 180 − 60
    assert decide(179, my_sec, in_last_section=True) == "run"       # 걷기는 1초 모자란다
    assert decide(130, my_sec, in_last_section=True) == "run"       # 70 <= 130 − 60
    assert decide(105, my_sec, in_last_section=True) == "sprint"    # 45 <= 105 − 60
    # 그보다 빠듯해도 전속력으로 버스보다 먼저 닿으면 "못 탑니다"가 아니라 "빠듯하다"고 한다.
    assert decide(104, my_sec, in_last_section=True) == "tight"
    assert decide(45, my_sec, in_last_section=True) == "tight"
    # 전속력으로도 버스보다 늦으면 "타기 어렵습니다". 바로 앞 구간에서는 "못 탑니다"라고 단정하지 않는다.
    assert decide(44, my_sec, in_last_section=True) == "unlikely"
    assert decide(0, my_sec, in_last_section=True) == "unlikely"
    # 버스가 더 멀리 있으면 예전과 같다. "tight"와 "unlikely"는 나오지 않는다.
    assert decide(75, my_sec) == "sprint"
    assert decide(74, my_sec) == "miss"


def test_at_the_stop_you_wait_instead_of_running():
    # 2026-12-04 상도역 정류장 바로 옆에서 "뛰세요 · 버스 1분 뒤"가 나왔다. 이미 정류소에 있으면 버스가 와서 선다
    from runornot import AT_STOP_HEADLINE, decide, headline, message
    my = {"walk": 20, "run": 12, "sprint": 9}
    assert decide(45, my, in_last_section=True) == "tight"
    assert decide(45, my, in_last_section=True, at_stop=True) == "walk"
    assert headline("walk", at_stop=True) == AT_STOP_HEADLINE and headline("walk") == "걸으세요"
    assert message("walk", None, 45, at_stop=True).startswith(AT_STOP_HEADLINE)
