"""subway.py·subway_data.py 테스트. 응답 모양은 2026-12-02 숭실대입구(살피재)역·7호선의 실제 응답을 따랐다(값은 지어냄)."""
import math
from datetime import datetime

import pytest

import subway
import subway_data
from arrivals import KST

NOW = datetime(2026, 12, 2, 21, 0, 0, tzinfo=KST).timestamp()


def made(sec_ago: float) -> str:
    return datetime.fromtimestamp(NOW - sec_ago, KST).strftime("%Y-%m-%d %H:%M:%S")


def arrival_row(**over):
    row = {"subwayId": "1007", "updnLine": "상행", "trainLineNm": "장암행 - 남성방면", "statnFid": "1007000739",
           "statnTid": "1007000737", "statnId": "1007000738", "statnNm": "숭실대입구(살피재)", "btrainNo": "7352",
           "bstatnNm": "장암", "barvlDt": "120", "arvlMsg2": "전역 출발", "arvlCd": "3", "recptnDt": made(0),
           "lstcarAt": "0", "btrainSttus": "일반"}
    row.update(over)
    return row


# ---------------------------------------------------------------- 역 안 시간
def test_station_access_for_soongsil_depth():
    # 깊이 44.5 m(B6) → 경사면 89 m. 걸음: 178초 + 평지 187~355 m ÷ 1.2 + (5+3×6)~(10+5×6)초
    lo, hi = subway.station_access(44.53, "walk", floors=6)
    assert lo == pytest.approx(89.06 / 0.5 + 187 / 1.2 + 23, abs=0.1)
    assert hi == pytest.approx(89.06 / 0.5 + 355 / 1.2 + 40, abs=0.1)
    assert 350 < lo < hi < 520  # 약 6분 ~ 8분 30초. 3분 안에는 닿지 않는다
    run_lo, run_hi = subway.station_access(44.53, "run", floors=6)
    assert run_lo < lo and run_hi < hi
    assert run_hi == pytest.approx(89.06 / 0.5 + 355 / 2.2 + 40, abs=0.1)  # 늦은 끝: 에스컬레이터에 서 있을 때
    assert run_lo > 180
    # 층수를 모르면 깊이 7.5 m마다 한 층으로 어림한다 (44.5 m → 6층)
    assert subway.station_access(44.53, "walk") == (lo, hi)


def test_floors_of():
    assert subway.floors_of("B6") == 6 and subway.floors_of("지상") == 0 and subway.floors_of("?") is None


def test_shallow_station_is_faster_and_bands_are_used():
    shallow = subway.station_access(10.0, "walk")
    deep = subway.station_access(44.5, "walk")
    assert shallow[1] < deep[0]


def test_station_access_rejects_bad_input_and_uses_measured_values(monkeypatch):
    with pytest.raises(ValueError):
        subway.station_access(math.nan, "walk")
    with pytest.raises(ValueError):
        subway.station_access(10.0, "sprint")  # 역 안에는 전속력이 없다
    monkeypatch.setitem(subway.STATION_ACCESS_SEC, ("7", "숭실대입구"), {"walk": (400.0, 420.0)})
    assert subway.station_access(44.5, "walk", "7", "숭실대입구(살피재)") == (400.0, 420.0)
    assert subway.station_access(44.5, "run", "7", "숭실대입구(살피재)") != (400.0, 420.0)  # 잰 값이 없는 속도는 어림


def test_platform_times_uses_run_inside_for_sprint():
    access = {"walk": (300.0, 400.0), "run": (150.0, 250.0)}
    got = subway.platform_times({"walk": 100.0, "run": 60.0, "sprint": 40.0}, access, policy="worst")
    assert got == {"walk": 500.0, "run": 310.0, "sprint": 290.0}


def test_platform_times_uses_the_middle_of_station_time_by_default():
    # 역 안 시간은 가운데로 (늦은 끝은 에스컬레이터가 꽉 찬 때다). 2026-12-03: 12분 뒤 열차를 놓친다고 하던 것
    access = {"walk": (300.0, 400.0), "run": (150.0, 250.0)}
    got = subway.platform_times({"walk": 100.0, "run": 60.0, "sprint": 40.0}, access)
    assert got == {"walk": 450.0, "run": 260.0, "sprint": 240.0}


def test_transfer_sec():
    assert subway.transfer_sec(159, "walk") == pytest.approx(132.5)
    assert subway.transfer_sec(159, "sprint") == subway.transfer_sec(159, "run")


# ---------------------------------------------------------------- 도착 예측
def test_parse_arrivals_ranges_and_age():
    data = {"realtimeArrivalList": [
        arrival_row(barvlDt="420", arvlMsg2="7분 후 (신대방삼거리)", arvlCd="99", btrainNo="7354", recptnDt=made(20)),
        arrival_row(),
    ]}
    got = subway.parse_arrivals(data, now=NOW)
    assert [a.train_no for a in got] == ["7352", "7354"]
    assert (got[0].eta_lo, got[0].eta_hi) == (90.0, 150.0)
    assert (got[1].eta_lo, got[1].eta_hi) == (370.0, 430.0)  # 420 ± 30 에서 20초 전에 만든 값이라 20을 뺀다
    assert got[0].prev_id == "1007000739" and got[0].next_id == "1007000737" and got[0].updn == "상행"
    assert got[0].toward == "남성 방면"


def test_toward_says_the_next_station_not_the_terminal():
    assert subway.toward_of("장암행 - 남성방면") == "남성 방면"
    assert subway.toward_of("석남행 - 상도(중앙대앞)방면") == "상도(중앙대앞) 방면"
    assert subway.toward_of("", next_name="남성") == "남성 방면"
    assert subway.toward_of("장암행") == ""


def test_message_names_the_side():
    t = trains((150.0, 210.0))
    t = [t[0]._replace(toward="남성 방면")]
    assert subway.message("run", t[0], None) == "뛰세요. 남성 방면 열차는 3분 뒤에 와요."


def test_parse_arrivals_codes_departed_stale_and_other_lines():
    data = {"realtimeArrivalList": [
        arrival_row(barvlDt="0", arvlCd="0", btrainNo="A"),            # 진입: 0~30초
        arrival_row(barvlDt="0", arvlCd="1", btrainNo="B", recptnDt=made(5)),  # 도착해 있다
        arrival_row(barvlDt="0", arvlCd="2", btrainNo="C"),            # 떠났다
        arrival_row(btrainNo="D", recptnDt=made(500)),                 # 오래된 값
        arrival_row(btrainNo="E", subwayId="1004"),                    # 다른 노선
        arrival_row(barvlDt="0", arvlCd="99", btrainNo="F"),           # 언제 올지 모른다
        "이상한 줄",
    ]}
    got = subway.parse_arrivals(data, now=NOW, subway_id="1007")
    assert {a.train_no for a in got} == {"A", "B"}
    b = next(a for a in got if a.train_no == "B")
    assert b.eta_lo == -5.0 and b.leaves_by() == 15.0
    assert subway.parse_arrivals(None, now=NOW) == [] and subway.parse_arrivals({"x": 1}, now=NOW) == []


def test_arrived_train_trusts_the_code_over_the_seconds():
    # 실제로 "숭실대입구(살피재) 도착"인데 남은 초가 60으로 온 적이 있다
    data = {"realtimeArrivalList": [arrival_row(barvlDt="60", arvlCd="1", arvlMsg2="숭실대입구(살피재) 도착")]}
    got = subway.parse_arrivals(data, now=NOW)[0]
    assert (got.eta_lo, got.eta_hi) == (0.0, 0.0) and got.leaves_by() == 20.0


def test_for_direction():
    data = {"realtimeArrivalList": [arrival_row(), arrival_row(updnLine="하행", statnTid="1007000739", btrainNo="9")]}
    got = subway.parse_arrivals(data, now=NOW)
    assert [a.train_no for a in subway.for_direction(got, updn="하행")] == ["9"]
    assert [a.train_no for a in subway.for_direction(got, next_id="1007000737")] == ["7352"]


# ---------------------------------------------------------------- 판정
def trains(*etas):
    return [subway.TrainArrival(str(i), "1007", "상행", "", "장암", lo, hi, "99", "", False, False, "", "")
            for i, (lo, hi) in enumerate(etas)]


def test_decide_picks_the_slowest_speed_that_makes_it():
    t = trains((290.0, 350.0), (650.0, 710.0))
    # 문 닫기 전 = 290 + 20 − 10 = 300초
    assert subway.decide({"walk": 500, "run": 300, "sprint": 250}, t)[0] == "run"
    assert subway.decide({"walk": 290, "run": 200, "sprint": 150}, t)[0] == "walk"
    answer, this, nxt = subway.decide({"walk": 500, "run": 400, "sprint": 301}, t)
    assert answer == "miss" and this.train_no == "0" and nxt.train_no == "1"
    with pytest.raises(ValueError):
        subway.decide({"walk": 1, "run": 1, "sprint": 1}, [])


def test_message():
    t = trains((150.0, 210.0), (530.0, 590.0))
    assert subway.message("run", t[0], t[1]) == "뛰세요. 열차는 3분 뒤에 와요."
    assert subway.message("miss", t[0], t[1]) == "이번 열차는 못 타요. 다음 열차는 9분 뒤에 와요."
    assert subway.message("miss", t[0], None).endswith("다음 열차 정보가 없어요.")


def test_soongsil_end_to_end_three_minutes_is_not_enough():
    # 출구 바로 앞(지상 0초)에서도, 3분 뒤 열차는 걸어서도 뛰어서도 못 탄다. (역 안만 달림 약 6분, 늦은 끝)
    access = {m: subway.station_access(44.53, m) for m in ("walk", "run")}
    my = subway.platform_times({"walk": 0.0, "run": 0.0, "sprint": 0.0}, access, policy="worst")
    assert subway.decide(my, trains((150.0, 210.0)))[0] == "miss"
    assert subway.decide(my, trains((600.0, 660.0)))[0] == "walk"


# ---------------------------------------------------------------- 열차 위치
STATIONS = {"1007000737": (37.4875, 126.9540), "1007000738": (37.4957, 126.9542), "1007000739": (37.5025, 126.9480)}


def position_row(**over):
    row = {"subwayId": "1007", "statnId": "1007000738", "statnNm": "숭실대입구(살피재)", "statnTnm": "장암",
           "updnLine": "0", "trainSttus": "1", "trainNo": "7350", "recptnDt": made(10), "directAt": "0", "lstcarAt": "0"}
    row.update(over)
    return row


def test_neighbor_id():
    assert subway.neighbor_id("1007000738", "0", ahead=True) == "1007000737"   # 상행은 번호가 준다
    assert subway.neighbor_id("1007000738", "0", ahead=False) == "1007000739"
    assert subway.neighbor_id("1007000738", "1", ahead=True) == "1007000739"
    assert subway.neighbor_id("x", "0", ahead=True) is None


def test_parse_positions_places_trains_by_status():
    data = {"realtimePositionList": [
        position_row(),                                      # 도착: 역 자리, 다음 역(737, 남쪽)으로 향함
        position_row(trainNo="A", trainSttus="0"),           # 진입: 앞 역(739)에서 80% 온 자리
        position_row(trainNo="B", trainSttus="2"),           # 출발: 다음 역 쪽으로 15%
        position_row(trainNo="C", statnId="9999999999"),     # 좌표 모름 → 뺀다
        position_row(trainNo="D", recptnDt=made(9999)),      # 너무 오래됨 → 뺀다
    ]}
    got = {p.train_no: p for p in subway.parse_positions(data, STATIONS, now=NOW)}
    assert set(got) == {"7350", "A", "B"}
    here, prev, nxt = STATIONS["1007000738"], STATIONS["1007000739"], STATIONS["1007000737"]
    assert (got["7350"].lat, got["7350"].lng) == here
    assert 170 < got["7350"].bearing < 190  # 남쪽
    # 10초 전에 찍힌 값이라 그만큼 앞으로 옮긴다. 역 사이 시간을 모르면 120초, 그중 서 있는 25초를 뺀 95초 동안 달린다
    run = subway_data.DEFAULT_SEGMENT_SEC - subway.DWELL_SEC
    assert got["A"].lat == pytest.approx(prev[0] + (here[0] - prev[0]) * (0.8 + 10 / run))
    assert got["B"].lat == pytest.approx(here[0] + (nxt[0] - here[0]) * (0.15 + 10 / run))
    assert got["7350"].age_sec == pytest.approx(10.0)


def test_positions_move_on_with_time_and_stop_where_the_way_is_unknown():
    here, nxt = STATIONS["1007000738"], STATIONS["1007000737"]
    run = subway_data.DEFAULT_SEGMENT_SEC - subway.DWELL_SEC

    def one(**over):
        return subway.parse_positions({"realtimePositionList": [position_row(**over)]}, STATIONS, now=NOW)[0]

    # 도착(1): 서 있는 30초(subway_data.DWELL_SEC) 동안은 역에, 그 뒤로는 다음 역 쪽으로
    stay = one(recptnDt=made(20))
    assert (stay.lat, stay.lng) == here
    left = one(recptnDt=made(subway.DWELL_SEC + 19))   # 떠난 지 19초
    assert left.lat == pytest.approx(here[0] + (nxt[0] - here[0]) * 19 / run)
    # 출발(2)이 오래 전이어도 아는 역(737)까지만 간다 — 그 너머(736) 좌표를 모르니 거기서 기다린다
    old = one(trainSttus="2", recptnDt=made(500))
    assert (old.lat, old.lng) == pytest.approx(nxt)
    # 진입(0)이 오래 전이면 이 역에 서 있다가 다음 역(737)으로 간다 (전에는 이 역에 멈춰 있었다)
    entered = one(trainSttus="0", recptnDt=made(300))
    assert (entered.lat, entered.lng) == pytest.approx(nxt)


def test_positions_give_the_way_ahead():
    p = subway.parse_positions({"realtimePositionList": [position_row(trainSttus="2", recptnDt=made(0))]},
                               STATIONS, now=NOW)[0]
    assert [a[0] for a in p.ahead] == list(subway.AHEAD_SEC)
    here, nxt = STATIONS["1007000738"], STATIONS["1007000737"]
    lats = [p.lat] + [a[1] for a in p.ahead]
    assert all(x > y for x, y in zip(lats, lats[1:]))  # 남쪽(다음 역)으로 점점 간다
    assert lats[0] < here[0] and lats[-1] > nxt[0]


def test_plan_uses_the_running_time_and_goes_on_past_the_next_station():
    a, b, c, d = (37.0, 127.0), (37.001, 127.0), (37.002, 127.0), (37.003, 127.0)
    run = subway._run_sec(90)            # 역 사이 90초 − 서 있는 30초 = 60초
    assert run == 60
    assert subway._run_sec(30) == subway.MIN_RUN_SEC   # 자료가 짧아도 순간이동하지 않는다
    gone = subway.DWELL_SEC

    def frac(p, t):   # b에서 몇 역 왔나 (b = 0, c = 1, d = 2)
        i = p.pts.index(b)
        return (p.measure(t) - p.cum[i]) / (p.cum[i + 1] - p.cum[i])

    out = subway._plan("2", a, [b, c, d], run, [run, run])   # 출발: b → c 15%에서
    assert frac(out, 0) == pytest.approx(0.15)
    assert frac(out, 30) == pytest.approx(0.65)
    assert frac(out, 0.85 * run + 10) == pytest.approx(1.0)           # c에 서 있다
    assert frac(out, 0.85 * run + gone + 30) == pytest.approx(1.5)    # 서 있다가 d 쪽으로 (전에는 c에서 멈췄다)
    assert frac(out, 9999) == pytest.approx(2.0)                      # 아는 마지막 역(d)에서 선다
    here = subway._plan("1", a, [b, c], run, [run])                   # 도착: b에 30초 서 있다가 떠난다
    assert frac(here, 10) == 0 and frac(here, gone + 60) == pytest.approx(1.0)
    entered = subway._plan("0", a, [b, c], run, [run])                # 진입: a → b 80%에서. b에 닿으면 서 있다가 c로
    assert entered.measure(0) == pytest.approx(0.8 * entered.cum[1])
    assert frac(entered, 0.2 * run + gone + 30) == pytest.approx(0.5)
    alone = subway._plan("2", a, [b], run, [])                        # 다음 역을 모르면 이 역에
    assert alone.point(alone.measure(100)) == b


def test_band_grows_with_age_and_leans_back():
    assert subway.band_sec(0) == (subway.BAND_BASE_SEC, subway.BAND_BASE_SEC)
    back, front = subway.band_sec(120)
    assert back > front > subway.BAND_BASE_SEC                       # 늦는 쪽이 더 길다
    assert subway.band_sec(10**6) == (subway.BAND_BACK_MAX, subway.BAND_FRONT_MAX)


def test_old_position_moves_past_the_next_station_with_a_band():
    # 2026-12-05: 상도에서 출발한 지 123초 된 7호선 열차가 숭실대입구 근처에 멈춰 보였다. 남성 쪽으로 더 가야 한다
    adj = {"상도": {"숭실대입구"}, "숭실대입구": {"상도", "남성"}, "남성": {"숭실대입구", "이수"}, "이수": {"남성"}}
    net = subway_data.Network({"7": adj}, {}, {}, {})
    stations = {"1007000736": (37.4844, 126.9714), "1007000737": (37.4875, 126.9540),   # 이수·남성 (가짜 좌표)
                "1007000738": (37.4957, 126.9542), "1007000739": (37.5025, 126.9480)}  # 숭실대입구·상도
    coords = subway_data.StationCoords({("7", "상도"): stations["1007000739"], ("7", "숭실대입구"): stations["1007000738"],
                                        ("7", "남성"): stations["1007000737"], ("7", "이수"): stations["1007000736"]}, {})
    row = position_row(statnId="1007000739", statnNm="상도", statnTnm="이수", trainSttus="2", recptnDt=made(123))
    p = subway.parse_positions({"realtimePositionList": [row]}, stations, now=NOW, network=net, coords=coords)[0]
    ssu, namseong = stations["1007000738"], stations["1007000737"]
    assert namseong[0] < p.lat < ssu[0]          # 숭실대입구에 멈추지 않고 남성 쪽으로 가는 중
    assert [s for s, _ in p.band] == list(subway.BAND_SEC)
    first = p.band[0][1]
    assert first[0][0] > p.lat > first[-1][0]    # 띠가 지금 자리를 감싼다 (북 → 남)
    assert ssu in first                          # 사이의 역 자리를 지나 꺾인다


# ---------------------------------------------------------------- 노선 연결 (갈래길·고리)
ORDER_CSV = ("연번,호선,역명,소요시간,역간거리(km),호선별누계(km)\n"
             # 2호선: 고리(시청 … 충정로 시청) 뒤에 성수지선(용답 …)과 신정지선(도림천 …)
             "1,2,시청,00:00,0,0\n2,2,을지로입구,01:30,0.7,0.7\n3,2,성수,01:00,0.8,1.5\n4,2,건대입구,01:30,1.2,2.7\n"
             "5,2,신도림,02:30,1.8,4.5\n6,2,충정로,01:30,0.8,5.3\n7,2,시청,01:30,1.1,6.4\n"
             "8,2,용답,03:00,2.3,8.7\n9,2,신답,01:30,1,9.7\n10,2,신설동,01:30,1.2,10.9\n"
             "11,2,도림천,01:30,1,11.9\n12,2,까치산,02:30,1.4,13.3\n"
             # 7호선: 일자
             "13,7,이수,00:00,0,0\n14,7,남성,01:30,1,1\n15,7,숭실대입구,01:30,1,2\n16,7,상도,01:30,1,3\n")
LINE_INFO = [{"STATION_NM": n, "LINE_NUM": l, "FR_CODE": f} for n, l, f in [
    ("시청", "02호선", "201"), ("을지로입구", "02호선", "202"), ("성수", "02호선", "211"), ("건대입구", "02호선", "212"),
    ("신도림", "02호선", "234"), ("충정로", "02호선", "243"), ("용답", "02호선", "211-1"), ("신답", "02호선", "211-2"),
    ("신설동", "02호선", "211-4"), ("도림천", "02호선", "234-1"), ("까치산", "02호선", "234-4"),
    ("이수", "07호선", "736"), ("남성", "07호선", "737"), ("숭실대입구", "07호선", "738"), ("상도", "07호선", "739")]]


@pytest.fixture
def net(tmp_path):
    import json
    (tmp_path / "o.csv").write_bytes(ORDER_CSV.encode("cp949"))
    (tmp_path / "i.json").write_text(json.dumps(LINE_INFO, ensure_ascii=False), encoding="utf-8")
    return subway_data.load_network(tmp_path / "o.csv", tmp_path / "i.json")


def test_railway_orders_make_line1_branches(tmp_path):
    import json
    # 국가철도공단 파일은 운행 계통마다 처음부터 끝까지 적는다. 겹친 곳은 합쳐지고, 구로·금천구청에서 갈라진다
    rail = ("철도운영기관명,선명,역명,역간거리\n"
            "코레일,1호선(경인선),신도림,1.5\n코레일,1호선(경인선),구로,1.1\n코레일,1호선(경인선),구일,1.4\n"
            "코레일,1호선(광명선),신도림,1.5\n코레일,1호선(광명선),구로,1.1\n코레일,1호선(광명선),가산디지털단지,2\n"
            "코레일,1호선(광명선),독산,1.2\n코레일,1호선(광명선),금천구청,1.9\n코레일,1호선(광명선),광명,4.7\n"
            "코레일,1호선(경부선),금천구청,1.9\n코레일,1호선(경부선),석수,1.5\n")
    (tmp_path / "o.csv").write_bytes("연번,호선,역명\n1,1,서울역\n2,1,시청\n".encode("cp949"))
    (tmp_path / "r.csv").write_bytes(rail.encode("cp949"))
    (tmp_path / "i.json").write_text(json.dumps([]), encoding="utf-8")
    net = subway_data.load_network(tmp_path / "o.csv", tmp_path / "i.json", [tmp_path / "r.csv"])
    g = net.adjacent["1"]
    assert g["구로"] == {"신도림", "구일", "가산디지털단지"}
    assert g["금천구청"] == {"독산", "광명", "석수"}
    assert subway.next_and_prev(net, "1001", "구로", "인천", "1")[0] is None  # 인천이 그래프에 없으면 모른다
    assert subway.next_and_prev(net, "1001", "구로", "광명", "1") == ("가산디지털단지", None)
    assert subway.next_and_prev(net, "1001", "금천구청", "석수", "1") == ("석수", None)
    assert subway_data.line_key_of("1호선(서동탄선)") == "1" and subway_data.line_key_of("수인분당") == "수인분당"


def test_positions_learn_unknown_station_ids_from_other_trains():
    # 수인분당선처럼 역 번호 규칙을 모르는 노선: 다른 열차가 있는 역의 ID로 다음 역 좌표를 찾는다
    net = subway_data.Network({"수인분당": {"선릉": {"선정릉"}, "선정릉": {"선릉"}}}, {}, {}, {})
    stations = {"1075075220": (37.5045, 127.0490), "1075075221": (37.5103, 127.0438)}
    data = {"realtimePositionList": [
        position_row(subwayId="1075", statnId="1075075220", statnNm="선릉", statnTnm="선정릉", trainNo="1", trainSttus="2"),
        position_row(subwayId="1075", statnId="1075075221", statnNm="선정릉", statnTnm="선릉", trainNo="2")]}
    p = {x.train_no: x for x in subway.parse_positions(data, stations, now=NOW, network=net)}["1"]
    assert p.toward == "선정릉 방면" and p.lat > stations["1075075220"][0]


def test_standard_station_coords(tmp_path):
    p = tmp_path / "s.csv"
    p.write_text("역번호,역사명,노선번호,노선명,역위도,역경도\n"
                 "0738,숭실대입구(살피재),S1107,7호선,37.4963,126.9536\n"
                 "S110,북한산우이,L11UI,우이신설선,37.6630,127.0127\n"
                 "1749,서동탄역,I4101,경부선,37.1957,127.0973\n"
                 "1,양평,x,5호선,37.5257,126.8857\n2,양평,x,경의중앙선,37.4927,127.4918\n"
                 "9,서면,x,부산 도시철도 1호선,35.15,129.05\n", encoding="utf-8")
    c = subway_data.load_station_coords(p)
    assert c.find("7", "숭실대입구") == (37.4963, 126.9536)
    assert c.find("1", "서동탄") == (37.1957, 127.0973)      # 경부선 = 1호선
    assert c.find("우이신설", "북한산우이") is not None
    assert c.find("5", "양평") == (37.5257, 126.8857)        # 같은 이름, 다른 역: 노선으로 가린다
    assert c.find(None, "양평") is None                       # 노선을 모르면 어느 양평인지 모른다
    assert c.find("1", "서면") is None                        # 수도권 밖은 넣지 않는다


def test_positions_prefer_standard_coords():
    coords = subway_data.StationCoords({("7", "숭실대입구"): (37.4963, 126.9536)}, {"숭실대입구": [(37.4963, 126.9536)]})
    data = {"realtimePositionList": [position_row()]}
    p = subway.parse_positions(data, {}, now=NOW, coords=coords)[0]   # T Data 좌표가 없어도 놓인다
    assert (p.lat, p.lng) == (37.4963, 126.9536)


def test_station_id_rule():
    assert subway_data.station_id("1007", "738") == "1007000738"
    assert subway_data.station_id("1002", "211-1") == "1002002111"
    assert subway_data.station_id("1005", "P549") == "1005080549"
    assert subway_data.station_id("1063", "K314") is None


def test_network_links_branches_to_their_junction(net):
    g = net.adjacent["2"]
    assert g["용답"] == {"성수", "신답"}          # 바로 앞 줄(시청)이 아니라 성수에서 갈라진다
    assert g["도림천"] == {"신도림", "까치산"}     # 바로 앞 줄(신설동)이 아니다
    assert "충정로" in g["시청"] and "을지로입구" in g["시청"]  # 고리가 닫힌다
    assert net.id_of[("1002", "용답")] == "1002002111"


def test_next_station_on_a_branch_goes_toward_the_terminal(net):
    # 성수역에서 신설동행: 본선 건대입구가 아니라 지선 용답으로
    assert subway.next_and_prev(net, "1002", "성수", "신설동", "1") == ("용답", None)  # 성수는 갈림역이라 앞 역을 모른다
    assert subway.next_and_prev(net, "1002", "용답", "신설동", "1") == ("신답", "성수")
    assert subway.next_and_prev(net, "1002", "도림천", "까치산", "0") == ("까치산", "신도림")
    assert subway.next_and_prev(net, "1002", "신답", "성수", "0") == ("용답", "신설동")


def test_next_station_on_the_loop_follows_inner_outer(net):
    # 외선("1")은 파일 순서(시계 방향), 내선("0")은 거꾸로. 종착역이 같아도 방향이 갈린다
    assert subway.next_and_prev(net, "1002", "을지로입구", "성수", "1") == ("성수", "시청")
    assert subway.next_and_prev(net, "1002", "을지로입구", "성수", "0") == ("시청", "성수")
    assert subway.next_and_prev(net, "1002", "충정로", "성수", "1") == ("시청", "신도림")


def test_next_station_handles_names_in_brackets_and_unknowns(net):
    assert subway.next_and_prev(net, "1007", "숭실대입구(살피재)", "장암", "0") == (None, None)  # 장암이 그래프에 없다
    assert subway.next_and_prev(net, "1007", "숭실대입구(살피재)", "이수", "0") == ("남성", "상도")
    assert subway.next_and_prev(net, "1007", "총신대입구(이수)", "상도", "1") == ("남성", None)
    assert subway.next_and_prev(None, "1007", "남성", "이수", "0") == (None, None)
    # 서울시가 붙여 주는 2호선 종착역 이름: "성수지선"(지선 열차가 성수로), "성수종착", "신도림지선"
    assert subway.next_and_prev(net, "1002", "신답", "성수지선", "0") == ("용답", "신설동")
    assert subway.next_and_prev(net, "1002", "까치산", "신도림지선", "1")[0] == "도림천"
    assert subway.next_and_prev(net, "1002", "성수종착", "성수종착", "1")[0] == "건대입구"


def test_parse_positions_uses_the_network_and_says_toward(net):
    stations = {"1002000211": (37.5446, 127.0560), "1002002111": (37.5620, 127.0509), "1002000212": (37.5404, 127.0705),
                "1002002112": (37.5700, 127.0460)}
    data = {"realtimePositionList": [position_row(subwayId="1002", statnId="1002000211", statnNm="성수",
                                                  statnTnm="신설동", updnLine="1", trainSttus="2", trainNo="2001")]}
    p = subway.parse_positions(data, stations, now=NOW, network=net)[0]
    assert p.next_name == "용답" and p.toward == "용답 방면"
    # 번호 순서로 정했다면 212(건대입구, 동쪽)로 향했을 것이다. 지선이니 용답(북쪽)으로 간다
    assert p.lat > stations["1002000211"][0] and p.bearing < 30 or p.bearing > 330


# ---------------------------------------------------------------- 파일 읽기
def test_load_and_find_depth(tmp_path):
    p = tmp_path / "depth.csv"
    p.write_bytes("연번,호선,역명,층수,형식,지반고,레일면고,선로기준정거장깊이,정거장깊이,비고\n"
                  "245,7,숭실대,B6,상대식,171.78,126.15,45.63,44.53,\n"
                  "1,1,서울,B2,섬식,129.99,117.04,12.95,11.85,\n".encode("cp949"))
    depths = subway_data.load_depths(p)
    d = subway_data.find_depth(depths, subway_data.line_of("1007"), "숭실대입구(살피재)")
    assert d.depth_m == 44.53 and d.floors == "B6"
    assert subway_data.find_depth(depths, "1", "서울역").depth_m == 11.85
    assert subway_data.find_depth(depths, "2", "서울역") is None
    assert subway_data.find_depth(depths, None, "서울역") is None


def test_load_transfers(tmp_path):
    p = tmp_path / "t.csv"
    p.write_bytes("연번,호선,환승역명,환승노선,환승거리,환승소요시간\n1,1,서울역,4호선,159,02:13\n".encode("cp949"))
    t = subway_data.find_transfer(subway_data.load_transfers(p), "1", "서울", "4")
    assert t.distance_m == 159 and t.official_sec == 133


def test_load_stations_converts_tm_and_averages(tmp_path):
    p = tmp_path / "s.csv"
    p.write_text("﻿지하철역ID,출입구번호,정류장ID,주변건물,출구와정류장간이동거리,지하철역X좌표,지하철역Y좌표\n"
                 "﻿1007000738,﻿3,﻿1,﻿x,﻿0,﻿195832.2,﻿444149.5\n"
                 "﻿1007000738,﻿3,﻿2,﻿x,﻿57,﻿195875.1,﻿444085.3\n", encoding="utf-8")
    lat, lng = subway_data.load_stations(p)["1007000738"]
    # TMAP의 숭실대입구역 좌표(37.49566, 126.95419)에서 200 m 안
    assert abs(lat - 37.49566) * 111000 < 200 and abs(lng - 126.95419) * 88000 < 200


def test_files_without_needed_columns_are_errors(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("a,b\n1,2\n", encoding="utf-8")
    for load in (subway_data.load_depths, subway_data.load_transfers, subway_data.load_stations):
        with pytest.raises(ValueError):
            load(p)


def test_match_numbers_pairs_arrivals_with_positions():
    # 2026-12-02 21:47 7호선: 도착 응답은 7110, 위치 응답은 7366 (같은 열차: 장승배기, 상행, 도봉산행)
    arr = subway.TrainArrival("7110", "1007", "상행", "도봉산행 - 남성방면", "도봉산", 150, 210, "99", "", False, False,
                              "", "", "남성 방면", "장승배기")
    known = subway.TrainArrival("7364", "1007", "상행", "", "도봉산", 0, 60, "1", "", False, False, "", "", "", "남성")
    pos = [subway.TrainPosition("7366", "1007", "", "장승배기", "0", "0", "도봉산", False, False, 5, 0, 0, None),
           subway.TrainPosition("7379", "1007", "", "장승배기", "1", "2", "온수", False, False, 5, 0, 0, None),
           subway.TrainPosition("7364", "1007", "", "남성", "0", "2", "도봉산", False, False, 5, 0, 0, None)]
    got = subway.match_numbers([arr, known], pos)
    assert [t.train_no for t in got] == ["7366", "7364"]
    assert subway.match_numbers([arr], pos[1:])[0].train_no == "7110"   # 짝이 없으면 그대로


def test_toward_of_drops_express_mark():
    assert subway.toward_of("구로행 - 역곡방면 (급행)") == "역곡 방면"


def _pos(no, at, nxt, dest, status="1", express=False, age=0):
    return subway.TrainPosition(no, "1007", "", at, "1", status, dest, express, False, age, 0, 0, None, nxt)


def test_arrivals_from_positions_fills_the_next_trains():
    # 가 - 나 - 다 - 라 (역 사이 120초 기본값). 다 역에서 기다린다
    graph = {"가": {"나"}, "나": {"가", "다"}, "다": {"나", "라"}, "라": {"다"}}
    net = subway_data.Network({"7": graph}, {}, {}, {})
    positions = [
        _pos("A", "가", "나", "라"),                    # 가에 서 있다 → 남은 몫 0.1×120 + 120 + 120 = 252초
        _pos("B", "나", "가", "가"),                    # 다에서 멀어지는 중
        _pos("C", "나", "다", "다"),                    # 다에서 끝난다
        _pos("D", "가", "나", "라", express=True),      # 급행은 서는지 몰라 뺀다
        _pos("E", "가", "나", "라", status="2", age=30),  # 가를 막 떠남: −0.15×120 + 240 − 30 = 192초
    ]
    got = subway.arrivals_from_positions(net, "7", "다", positions, [])
    assert [(t.train_no, round((t.eta_lo + t.eta_hi) / 2), t.toward, t.code) for t in got] == [
        ("E", 192, "라 방면", "pos"), ("A", 252, "라 방면", "pos")]
    assert got[0].eta_hi - got[0].eta_lo == 120             # 범위는 적어도 ±60초
    # 도착 응답에 같은 방향·비슷한 시간의 열차가 있으면 (번호가 달라도) 더하지 않는다. 괄호 붙은 방면도 같다고 본다
    known = subway.TrainArrival("X", "1007", "하행", "", "라", 260, 320, "99", "", False, False, "", "", "라(광장) 방면")
    assert [t.train_no for t in subway.arrivals_from_positions(net, "7", "다", positions, [known])] == ["E"]


def test_after_a_miss_the_next_train_is_one_i_can_catch():
    my = {"walk": 665, "run": 462, "sprint": 431}
    a = subway.build_answer(my, trains((60, 90), (200, 230), (800, 830)), {}, {"id": "1", "name": "역"}, {})
    assert a["answer"] == "miss" and a["nextBusVehId"] == "2" and "13분 뒤" in a["message"]
    assert subway.build_answer(my, trains((60, 90), (200, 230)), {}, {"id": "1", "name": "역"}, {})["nextBusVehId"] is None


def test_nearest_exit_picks_the_exit_on_my_side_of_the_station():
    import subway_data as sd
    # 숭실대입구역 둘레 출구 (OpenStreetMap, 2026-12-03). 정보과학관 쪽(동남)에서 오면 4번
    exits = [sd.Exit(37.4956527, 126.9539481, "2"), sd.Exit(37.4959585, 126.9541188, "3"),
             sd.Exit(37.4953038, 126.9546635, "4"), sd.Exit(37.4951391, 126.9544107, "1"),
             sd.Exit(37.5100, 126.9700, "9")]                                  # 다른 역의 출구
    station = (37.4963, 126.9536)
    assert sd.nearest_exit(exits, station, (37.4950, 126.9600)).ref == "4"
    assert sd.nearest_exit(exits, station, (37.4990, 126.9520)).ref == "3"
    assert sd.nearest_exit(exits, (37.60, 127.10), (37.4950, 126.9600)) is None   # 둘레에 출구가 없으면 역 가운데로
    assert sd.nearest_exit(None, station, (37.4950, 126.9600)) is None
