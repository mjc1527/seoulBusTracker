import pytest

from runornot import (
    Crosswalk,
    decide,
    eta_one_stop_away,
    exclude_reason,
    find_stop,
    manhattan_m,
    message,
    parse_stops,
    time_to_stop,
    wait_at_arrival,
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


# ---------------------------------------------------------------- 3·4. 버스 쪽
def test_exclude_reason():
    assert exclude_reason({"isRunning": True, "dataAgeSec": 16}) is None
    assert exclude_reason({"isRunning": False, "dataAgeSec": 16}) == "운행 중이 아니다"
    assert exclude_reason({"isRunning": True, "dataAgeSec": 61}) == "위치가 오래됐다"
    assert exclude_reason({"isRunning": True}) == "위치가 오래됐다"  # 나이를 모르면 쓰지 않는다


def test_eta_one_stop_away_divides_distance_by_speed():
    # 정류소에서 북쪽으로 0.002도(약 222 m) 떨어진 버스, 구간 속도 36 km/h = 10 m/s → 약 22초
    stop = find_stop(parse_stops(ITEMS), "119000076")
    eta = eta_one_stop_away(stop.lat + 0.002, stop.lng, stop, data_age_sec=0)
    assert eta == pytest.approx(22.2, abs=0.2)


def test_eta_one_stop_away_subtracts_data_age_and_stops_at_zero():
    stop = find_stop(parse_stops(ITEMS), "119000076")
    # 위치가 10초 전의 것이면 그만큼 덜 남았다.
    assert eta_one_stop_away(stop.lat + 0.002, stop.lng, stop, 10) == pytest.approx(12.2, abs=0.2)
    # 남은 시간보다 오래된 위치면 이미 도착한 것으로 보고 0이다. 음수가 되지 않는다.
    assert eta_one_stop_away(stop.lat + 0.002, stop.lng, stop, 40) == 0


def test_eta_one_stop_away_needs_a_speed():
    # 구간 속도가 0이면 나눌 수 없다.
    stop = find_stop(parse_stops(ITEMS), "119000076")._replace(speed_kmh=0)
    assert eta_one_stop_away(stop.lat + 0.002, stop.lng, stop, 0) is None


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
    crosswalk = Crosswalk(at_m=120, green_sec=30, red_sec=60, signal=(False, 20))
    assert time_to_stop(240, 1.2, crosswalks=[crosswalk]) == (210, 210)
    # 같은 길을 2.4 m/s로 뛰면 50초 뒤에 닿는다. 위치 120 % 90 = 30 (빨강이 막 켜짐) → 60초 기다린다.
    assert time_to_stop(240, 2.4, crosswalks=[crosswalk]) == (160, 160)


def test_time_to_stop_counts_exit_time_before_the_crosswalk():
    # 건물을 나오는 30초도 횡단보도에 닿는 시각에 들어간다. 130초 뒤 → 위치 200 % 90 = 20 (초록) → 0초
    crosswalk = Crosswalk(at_m=120, green_sec=30, red_sec=60, signal=(False, 20))
    assert time_to_stop(240, 1.2, exit_sec=30, crosswalks=[crosswalk]) == (230, 230)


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


def test_message_adds_next_bus_except_when_walking():
    assert message("walk", 540) == "걸어도 됩니다."
    assert message("run", 540) == "뛰면 탑니다. 다음 버스는 9분 뒤입니다."
    assert message("sprint", 599) == "전속력으로 뛰어야 합니다. 다음 버스는 9분 뒤입니다."
    assert message("miss", 45) == "못 탑니다. 다음 버스는 곧 옵니다."
    assert message("miss") == "못 탑니다."  # 다음 버스를 모르면 답만 말한다
