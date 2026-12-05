from datetime import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import runornot_api
import signal_wait
from runornot import find_stop, parse_stops
from runornot_api import build_answer, router
from signals import load_intersections
from test_arrivals import stop_row
from test_walkroute import GATE, NO_SIGNAL, ROUTE, SIGNAL, TWO_REDS, measured, tdata_row

KST = runornot_api.KST
# 일요일 낮. 도착 예측이 만들어진 지 10초 뒤에 출발한다.
NOW = datetime(2026, 11, 29, 13, 22, 17, tzinfo=KST).timestamp()
STOP_ITEMS = [{"busRouteNm": "753", "seq": "51", "station": "119000076", "arsId": "20169", "stationNm": "숭실대중문앞",
               "gpsX": "126.957055", "gpsY": "37.49515", "fullSectDist": "448", "direction": "상도동", "sectSpd": "36"}]
STOP = find_stop(parse_stops(STOP_ITEMS), "119000076")
START = (37.49620, 126.95750)   # 지어낸 출발 위치 (ROUTE의 첫 점)


def store_at(now):
    return measured(TWO_REDS, measured_at=now - 3600)


# ---------------------------------------------------------------- 답 만들기 (계산만)
def test_build_answer_with_everything_available():
    # 이번 버스 460초 뒤(470초 예측이 10초 묵었다), 다음 버스 1,047초 뒤.
    # 걷는 길 190 m, 152 m 지점에 횡단보도. 출발할 때 "빨강, 50초 남음"(4초 전에 만들어진 값).
    row = tdata_row(NOW - 4, nt=("stop-And-Remain", 500), st=("stop-And-Remain", 500))
    answer = build_answer(STOP, START, [stop_row()], ROUTE, [SIGNAL, NO_SIGNAL], [GATE], store_at(NOW),
                          {"2589": (NOW - 1, row)}, NOW)
    assert answer["busEtaSec"] == 460 and answer["nextBusSec"] == 1047
    assert answer["busVehId"] == "111033035" and answer["nextBusVehId"] == "111033543"   # 지도에서 탈 버스를 찾는 데 쓴다
    assert answer["walkM"] == 190 and answer["walkSource"] == "tmap"
    assert answer["crosswalks"] == [{"atM": 152, "lengthM": 20, "signal": "live"}]
    assert answer["unknownSignals"] == 0
    # 걷기: 190 ÷ 1.2 = 158초 + 횡단보도 대기 60초 = 218초. 버스는 460초 뒤, 여유 30초 → 걸어도 된다.
    assert answer["mySec"]["walk"] == 218
    assert answer["answer"] == "walk"
    assert (answer["headline"], answer["detail"]) == ("걸으세요", ["버스 7분 뒤"])
    assert answer["message"] == "걸으세요. 버스는 7분 뒤 도착합니다."
    assert answer["stop"] == {"id": "119000076", "seq": 51, "name": "숭실대중문앞"}


def test_build_answer_changes_with_the_bus_time():
    row = tdata_row(NOW - 4, nt=("stop-And-Remain", 500), st=("stop-And-Remain", 500))

    def ask(seconds):
        items = [stop_row(traTime1=str(seconds + 10), arrmsg1="곧")]
        return build_answer(STOP, START, items, ROUTE, [SIGNAL], [GATE], store_at(NOW), {"2589": (NOW - 1, row)}, NOW)

    walk, run, sprint = (ask(10_000)["mySec"][k] for k in ("walk", "run", "sprint"))
    assert walk > run > sprint
    # 응답의 시간은 초로 반올림돼 있으므로, 경계에서 2초씩 떨어진 값으로 본다. (여유는 30초다)
    assert ask(walk + 32)["answer"] == "walk"
    assert ask(walk + 28)["answer"] == "run"      # 걷기로는 조금 모자란다
    assert ask(run + 28)["answer"] == "sprint"
    late = ask(sprint + 28)
    assert late["answer"] == "miss"
    assert (late["headline"], late["detail"]) == ("다음 버스를 타세요", ["다음 버스 17분 뒤"])


def test_build_answer_says_unknown_without_a_bus_time():
    # 도착 예측을 못 받았거나 오는 버스가 없으면 "못 탑니다"가 아니라 "알 수 없다"고 답한다.
    waiting = stop_row(arrmsg1="출발대기", vehId1="0", arrmsg2="출발대기", vehId2="0")
    for items in (None, [], [waiting]):
        answer = build_answer(STOP, START, items, ROUTE, [SIGNAL], [], {}, {}, NOW)
        assert answer["answer"] == "unknown"
        assert (answer["headline"], answer["detail"]) == ("버스 정보가 없어요", ["잠시 뒤에 다시 눌러 주세요"])
        assert answer["busEtaSec"] is None
        assert answer["mySec"]["walk"] > 0    # 내가 걸리는 시간은 그래도 알려 준다


def test_build_answer_falls_back_to_straight_distance_without_a_route():
    # 걷는 길을 못 받으면 남북 + 동서 거리로 대신한다. 횡단보도는 알 수 없다.
    for walk_json in (None, {}, {"error": "x"}):
        answer = build_answer(STOP, START, [stop_row()], walk_json, [SIGNAL], [GATE], store_at(NOW), {}, NOW)
        assert answer["walkSource"] == "straight"
        assert answer["crosswalks"] == [] and answer["unknownSignals"] is None
        assert answer["walkM"] == pytest.approx(116 + 39, abs=2)   # 북쪽으로 약 116 m, 동쪽으로 약 39 m 떨어져 있다
        assert answer["answer"] in ("walk", "run", "sprint", "miss")


def test_build_answer_uses_the_data_file_when_there_is_no_live_signal():
    answer = build_answer(STOP, START, [stop_row()], ROUTE, [SIGNAL], [GATE], {}, {}, NOW)
    assert answer["crosswalks"] == [{"atM": 152, "lengthM": 20, "signal": "range"}]
    # 횡단보도 자료도 없고 신호도 못 받았으면, 모르는 횡단보도가 1곳 있다고 알려 준다.
    assert build_answer(STOP, START, [stop_row()], ROUTE, [], [GATE], {}, {}, NOW)["unknownSignals"] == 1


def test_build_answer_adds_a_wait_for_each_crosswalk_with_an_unknown_signal(monkeypatch):
    # 신호를 알 수 없는 횡단보도가 1곳이면, 속도마다 걸리는 시간에 30초를 더한다. 0초로 두면 답이 실제보다 빠르게 나온다.
    # (어림표 signal_wait.json이 없을 때. 있을 때는 아래 test_build_answer_uses_the_wait_model_for_unknown_signals)
    monkeypatch.setattr(signal_wait, "_load", lambda: None)
    known = build_answer(STOP, START, [stop_row()], ROUTE, [NO_SIGNAL], [], {}, {}, NOW)    # 신호등이 없는 횡단보도
    unknown = build_answer(STOP, START, [stop_row()], ROUTE, [], [GATE], {}, {}, NOW)       # 신호를 모르는 횡단보도
    assert (known["unknownSignals"], known["unknownWaitSec"]) == (0, 0)
    assert (unknown["unknownSignals"], unknown["unknownWaitSec"]) == (1, 30)
    for name in ("walk", "run", "sprint"):
        assert unknown["mySec"][name] == known["mySec"][name] + 30
    # 더하는 시간은 설정값을 따른다.
    monkeypatch.setattr(runornot_api.runornot, "UNKNOWN_SIGNAL_WAIT_SEC", 50.0)
    assert build_answer(STOP, START, [stop_row()], ROUTE, [], [GATE], {}, {}, NOW)["mySec"]["walk"] == known["mySec"]["walk"] + 50
    # 걷는 길을 못 받았으면 횡단보도가 몇 곳인지 몰라서 더하지 않는다.
    assert build_answer(STOP, START, [stop_row()], None, [], [GATE], {}, {}, NOW)["unknownWaitSec"] == 0


def test_build_answer_uses_the_wait_model_for_unknown_signals(monkeypatch):
    # 곁의 C-ITS 교차로(GATE)의 주기 100초·초록 20초. 초록 가운데 건너는 시간(길이 ÷ 2.2 m/s)은 빼고 센다
    # (signal_wait.usable_green): 빨강만이면 80² / (2·100) = 32초인데, 이 길의 횡단보도로는 40초
    known = build_answer(STOP, START, [stop_row()], ROUTE, [NO_SIGNAL], [], {}, {}, NOW)
    model = {"lengthEdges": [10.0], "lengthWaits": [25.0, 40.0], "cits": {str(GATE.itst_id): [[100.0, 20.0]] * 24}}
    monkeypatch.setattr(signal_wait, "_load", lambda: model)
    got = build_answer(STOP, START, [stop_row()], ROUTE, [], [GATE], {}, {}, NOW)
    assert (got["unknownSignals"], got["unknownWaitSec"]) == (1, 40)
    assert got["mySec"]["walk"] == known["mySec"]["walk"] + 40


def test_build_answer_adds_the_time_to_leave_the_building():
    base = build_answer(STOP, START, [stop_row()], ROUTE, [], [], {}, {}, NOW)
    slow = build_answer(STOP, START, [stop_row()], ROUTE, [], [], {}, {}, NOW, exit_sec=45)
    assert slow["mySec"]["walk"] == base["mySec"]["walk"] + 45
    assert (base["exitSec"], base["insideGuess"]) == (0, False)   # START는 걷는 길의 첫 점: 길 위다
    assert (slow["exitSec"], slow["insideGuess"]) == (45, False)


def test_build_answer_guesses_inside_when_the_walk_starts_far_away():
    # 위치 오차가 작아도 건물 안일 수 있다(2026-12-03). 걷는 길 첫 점이 내 자리에서 35 m 넘게 떨어져 있으면
    # 아직 길에 나서지 못한 것으로 보고 120초를 더한다. 잰 시간(exit_sec)이 있으면 그것을 쓴다.
    base = build_answer(STOP, START, [stop_row()], ROUTE, [], [], {}, {}, NOW)
    inside = (START[0] + 0.0005, START[1])   # 북쪽으로 약 55 m
    near = (START[0] + 0.0002, START[1])     # 약 22 m: 길 위로 친다
    guess = build_answer(STOP, inside, [stop_row()], ROUTE, [], [], {}, {}, NOW)
    assert (guess["exitSec"], guess["insideGuess"]) == (120, True)
    assert guess["mySec"]["walk"] == base["mySec"]["walk"] + 120
    on_road = build_answer(STOP, near, [stop_row()], ROUTE, [], [], {}, {}, NOW)
    assert (on_road["exitSec"], on_road["insideGuess"]) == (0, False)
    measured = build_answer(STOP, inside, [stop_row()], ROUTE, [], [], {}, {}, NOW, exit_sec=45)
    assert (measured["exitSec"], measured["insideGuess"]) == (45, False)


# ---------------------------------------------------------------- 주소 (바깥 API는 가짜로 바꿔 끼운다)
@pytest.fixture
def client(monkeypatch):
    calls = []

    async def stops(_client, route_id):
        calls.append(("stops", route_id))
        return STOP_ITEMS if route_id == "100100118" else None

    async def arrivals(_client, route_id):
        calls.append(("arrive", route_id))
        return [stop_row(mkTm=datetime.fromtimestamp(runornot_api.time.time() - 10, KST).strftime("%Y-%m-%d %H:%M:%S.0"))]

    async def walk(_client, start, end):
        calls.append(("tmap", start, end))
        return ROUTE

    async def signal(_client, itst_id, fresh=False):
        calls.append(("tdata", itst_id))
        now = runornot_api.time.time()
        return now - 1, tdata_row(now - 4, nt=("stop-And-Remain", 500), st=("stop-And-Remain", 500))

    monkeypatch.setattr(runornot_api, "fetch_stops", stops)
    monkeypatch.setattr(runornot_api, "fetch_arrivals", arrivals)
    monkeypatch.setattr(runornot_api, "fetch_walk", walk)
    monkeypatch.setattr(runornot_api, "fetch_signal", signal)
    monkeypatch.setattr(runornot_api, "signal_intersections", lambda: [GATE])
    monkeypatch.setattr(runornot_api, "signal_store", lambda: {})
    monkeypatch.setattr(runornot_api, "clock_row", lambda name, now, itst=None: None)  # 신호 시간표 계산은 test_signal_clock에서 본다
    monkeypatch.setattr(runornot_api, "crosswalks_near", lambda stop_id, lat, lng: [SIGNAL, NO_SIGNAL])
    monkeypatch.delenv("ALLOWED_ROUTES", raising=False)
    app = FastAPI()
    app.include_router(router)
    test_client = TestClient(app)
    test_client.calls = calls
    return test_client


BODY = {"routeId": "100100118", "stopId": "119000076", "lat": START[0], "lng": START[1]}


def test_endpoint_answers(client):
    r = client.post("/api/run-or-not", json=BODY)
    assert r.status_code == 200
    data = r.json()
    assert data["answer"] == "walk" and data["message"] == "걸으세요. 버스는 7분 뒤 도착합니다."
    assert data["busEtaSec"] == pytest.approx(460, abs=2)
    assert data["stop"]["name"] == "숭실대중문앞"
    # 걷는 길은 내 위치에서 정류소까지로 묻고, 신호는 횡단보도 곁의 교차로만 받는다.
    assert ("tmap", START, (37.49515, 126.957055)) in client.calls
    assert ("tdata", "2589") in client.calls


def test_endpoint_does_not_take_the_location_in_the_address(client):
    # 내 위치가 주소(URL)에 남지 않게 GET은 받지 않는다.
    assert client.get("/api/run-or-not", params=BODY).status_code == 405


@pytest.mark.parametrize("change", [
    {"routeId": "10010011"}, {"routeId": "abc"}, {"stopId": ""}, {"stopId": "1; drop"},
    {"lat": 91}, {"lat": 12.0}, {"lng": 200}, {"exitSec": -1}, {"exitSec": 5000}, {"seq": 0},
])
def test_endpoint_rejects_bad_input_before_calling_anything(client, change):
    assert client.post("/api/run-or-not", json={**BODY, **change}).status_code == 422
    assert client.calls == []


def test_endpoint_unknown_stop_and_route(client, monkeypatch):
    assert client.post("/api/run-or-not", json={**BODY, "stopId": "999"}).status_code == 404
    assert client.post("/api/run-or-not", json={**BODY, "seq": 52}).status_code == 404      # 순번이 다르면 다른 정류소다
    assert client.post("/api/run-or-not", json={**BODY, "routeId": "100100999"}).status_code == 503   # 정류소 목록을 못 받음
    monkeypatch.setenv("ALLOWED_ROUTES", "100100118")
    assert client.post("/api/run-or-not", json=BODY).status_code == 200
    assert client.post("/api/run-or-not", json={**BODY, "routeId": "100100999"}).status_code == 403


def test_endpoint_survives_failing_upstreams(client, monkeypatch):
    async def nothing(*_args):
        return None

    async def no_wait(seconds):
        pass

    monkeypatch.setattr(runornot_api.asyncio, "sleep", no_wait)   # 신호를 다시 받으려고 기다리는 시간을 없앤다
    monkeypatch.setattr(runornot_api, "fetch_walk", nothing)
    monkeypatch.setattr(runornot_api, "fetch_signal", nothing)
    data = client.post("/api/run-or-not", json=BODY).json()
    assert data["walkSource"] == "straight" and data["answer"] in ("walk", "run", "sprint", "miss")
    monkeypatch.setattr(runornot_api, "fetch_arrivals", nothing)
    assert client.post("/api/run-or-not", json=BODY).json()["answer"] == "unknown"


# ---------------------------------------------------------------- 쓸 수 없는 신호는 한 번 더 받는다
def test_usable_signal_asks_again_when_the_reading_is_about_to_change(monkeypatch):
    import asyncio

    waits, asked = [], []
    now = runornot_api.time.time()
    changing = (now, tdata_row(now - 3, nt=("stop-And-Remain", 5), st=("stop-And-Remain", 5)))      # 0.5초 남음: 버려지는 값
    settled = (now + 3, tdata_row(now, nt=("protected-Movement-Allowed", 195), st=("protected-Movement-Allowed", 195)))
    answers = [changing, settled]

    async def fake_fetch(_client, itst_id, fresh=False):
        asked.append(fresh)
        return answers.pop(0)

    async def fake_sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(runornot_api, "fetch_signal", fake_fetch)
    monkeypatch.setattr(runornot_api.asyncio, "sleep", fake_sleep)
    assert asyncio.run(runornot_api.usable_signal(None, "2589")) == settled
    assert waits == [runornot_api.SIGNAL_RETRY_WAIT_SEC]
    assert asked == [False, True]   # 두 번째는 기억해 둔 것을 쓰지 않고 새로 받는다


def test_usable_signal_does_not_wait_when_the_first_reading_is_fine(monkeypatch):
    import asyncio

    now = runornot_api.time.time()
    fine = (now, tdata_row(now - 3, nt=("stop-And-Remain", 300), st=("stop-And-Remain", 300)))
    calls = []

    async def fake_fetch(_client, itst_id, fresh=False):
        calls.append(fresh)
        return fine

    async def no_sleep(seconds):
        raise AssertionError("기다리면 안 된다")

    monkeypatch.setattr(runornot_api, "fetch_signal", fake_fetch)
    monkeypatch.setattr(runornot_api.asyncio, "sleep", no_sleep)
    assert asyncio.run(runornot_api.usable_signal(None, "2589")) == fine
    assert calls == [False]


def test_usable_signal_gives_up_after_one_more_try(monkeypatch):
    import asyncio

    async def nothing(_client, itst_id, fresh=False):
        return None

    async def fake_sleep(seconds):
        pass

    monkeypatch.setattr(runornot_api, "fetch_signal", nothing)
    monkeypatch.setattr(runornot_api.asyncio, "sleep", fake_sleep)
    assert asyncio.run(runornot_api.usable_signal(None, "2589")) is None


# ---------------------------------------------------------------- 자체 호출 상한과 파일 읽기
def test_daily_limit_stops_calls(monkeypatch):
    monkeypatch.setattr(runornot_api, "DAILY_LIMITS", {"tmap": 2})
    monkeypatch.setattr(runornot_api, "_calls", {})
    monkeypatch.setattr(runornot_api, "_calls_day", None)
    assert [runornot_api._take("tmap") for _ in range(3)] == [True, True, False]
    assert runornot_api._take("tdata") is True   # 상한을 두지 않은 종류는 막지 않는다


def test_load_intersections(tmp_path):
    path = tmp_path / "itst.csv"
    path.write_text("itstId,itstNm,lat,lon\n2589,숭실대정문,37.4953501,126.9566382\n9,좌표없음,,\n10,범위밖,137,126\n",
                    encoding="utf-8-sig")
    items = load_intersections(str(path))
    assert [(i.itst_id, i.name) for i in items] == [("2589", "숭실대정문")]
    assert items[0].lat == 37.4953501
    other = tmp_path / "other.csv"
    other.write_text("이름,주소\n가,나\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_intersections(str(other))


# ---------------------------------------------------------------- 검토에서 찾아 고친 것
def test_usable_signal_asks_again_when_only_one_direction_was_dropped(monkeypatch):
    import asyncio

    now = runornot_api.time.time()
    # 북은 쓸 수 있고 남만 0.5초 남아 버려졌다. 버려진 것이 내가 건널 방향일 수 있으므로 다시 받는다.
    partly = (now, tdata_row(now - 3, nt=("stop-And-Remain", 400), st=("stop-And-Remain", 5)))
    settled = (now + 3, tdata_row(now, nt=("stop-And-Remain", 370), st=("protected-Movement-Allowed", 300)))
    answers, asked = [partly, settled], []

    async def fake_fetch(_client, itst_id, fresh=False):
        asked.append(fresh)
        return answers.pop(0)

    async def fake_sleep(seconds):
        pass

    monkeypatch.setattr(runornot_api, "fetch_signal", fake_fetch)
    monkeypatch.setattr(runornot_api.asyncio, "sleep", fake_sleep)
    assert asyncio.run(runornot_api.usable_signal(None, "3082")) == settled
    assert asked == [False, True]


def test_seoul_calls_are_shared_and_failures_are_remembered_briefly(monkeypatch):
    import asyncio

    calls = []

    async def fake_json(_client, kind, method, url, **kwargs):
        calls.append(kind)
        await asyncio.sleep(0)   # 다른 물음이 끼어들 틈을 준다
        return {"msgHeader": {"headerCd": "0"}, "msgBody": {"itemList": [{"stId": "1"}]}} if kind == "arrive" else None

    monkeypatch.setattr(runornot_api, "_json", fake_json)
    monkeypatch.setattr(runornot_api, "_cache", {})
    monkeypatch.setattr(runornot_api, "_locks", {})
    monkeypatch.setenv("SEOUL_BUS_KEY", "test-key")

    async def many():
        return await asyncio.gather(*[runornot_api.fetch_arrivals(None, "100100118") for _ in range(5)])

    results = asyncio.run(many())
    assert all(r == [{"stId": "1"}] for r in results)
    assert calls == ["arrive"]              # 다섯 사람이 동시에 물어도 한 번만 부른다

    async def failing():
        first = await runornot_api.fetch_stops(None, "100100118")
        second = await runornot_api.fetch_stops(None, "100100118")
        return first, second

    assert asyncio.run(failing()) == (None, None)
    assert calls.count("stops") == 1        # 방금 실패한 것은 잠깐 동안 다시 부르지 않는다


def test_crosswalk_file_is_read_once_and_a_failed_read_is_retried_later(monkeypatch, tmp_path):
    reads = []

    def fake_load(path):
        reads.append(path)
        if path.endswith("missing.csv"):
            raise OSError("없음")
        return [SIGNAL, NO_SIGNAL]

    monkeypatch.setattr(runornot_api, "load_crosswalks", fake_load)
    monkeypatch.setattr(runornot_api, "_all_crosswalks", None)
    monkeypatch.setattr(runornot_api, "_crosswalks", {})
    monkeypatch.setattr(runornot_api, "_file_failed_at", {})
    # 읽지 못하면 빈 목록이고, 곧바로 다시 읽지 않는다. 하지만 빈 목록을 영영 기억하지도 않는다.
    monkeypatch.setenv("CROSSWALK_CSV", str(tmp_path / "missing.csv"))
    assert runornot_api.crosswalks_near("119000076", 37.49515, 126.957055) == []
    assert runornot_api.crosswalks_near("119000076", 37.49515, 126.957055) == []
    assert len(reads) == 1
    assert "119000076" not in runornot_api._crosswalks
    # 파일이 생기고 시간이 지나면 다시 읽는다. 그 뒤로는 정류소가 달라도 파일을 또 읽지 않는다.
    monkeypatch.setenv("CROSSWALK_CSV", str(tmp_path / "xw.csv"))
    monkeypatch.setattr(runornot_api, "_file_failed_at", {"crosswalks": runornot_api.time.monotonic() - 1000})
    assert runornot_api.crosswalks_near("119000076", 37.49515, 126.957055) == [SIGNAL, NO_SIGNAL]
    assert runornot_api.crosswalks_near("119000077", 37.4953, 126.9573) == [SIGNAL, NO_SIGNAL]
    assert runornot_api.crosswalks_near("999", 35.0, 129.0) == []      # 멀리 있는 정류소에는 둘레의 횡단보도가 없다
    assert len(reads) == 2


def test_build_answer_survives_an_oddly_shaped_route_and_store():
    odd_route = {"features": [{"geometry": "글자", "properties": {}}]}
    answer = build_answer(STOP, START, [stop_row()], odd_route, [SIGNAL], [GATE], {"2589": "글자"}, {}, NOW)
    assert answer["walkSource"] == "straight"
    nan_store = {"2589": {"주말 낮": {"st": {"pattern": [[float("nan"), 60]], "measured_at": NOW - 60}}}}
    answer = build_answer(STOP, START, [stop_row()], ROUTE, [SIGNAL], [GATE], nan_store, {}, NOW)
    assert answer["crosswalks"] == [{"atM": 152, "lengthM": 20, "signal": "range"}]


# ---------------------------------------------------------------- 버스가 바로 앞 구간에 있을 때
def test_build_answer_is_careful_when_the_bus_is_in_the_last_section():
    # 걷는 길이 없어 남북 + 동서 거리로 계산한다. 정류소에서 북쪽으로 약 111 m: 걷기 93초, 뛰기 50초, 전속력 32초쯤.
    start = (STOP.lat + 0.001, STOP.lng)

    def ask(message, tra_time):
        return build_answer(STOP, start, [stop_row(arrmsg1=message, traTime1=str(tra_time))], None, [], [], {}, {}, NOW)

    # 도착 예측이 만들어진 지 10초 지났으므로 남은 시간은 traTime1 − 10초다.
    far = ask("3분4초후[1번째 전]", 130)          # 120초 뒤, 버스는 아직 두 구간 앞
    assert (far["busInLastSection"], far["answer"]) == (False, "run")       # 뛰기 50 <= 120 − 30. 걷기 93은 안 된다
    near = ask("2분10초후[0번째 전]", 130)        # 같은 120초인데 바로 앞 구간에 들어와 있다
    assert (near["busInLastSection"], near["answer"]) == (True, "run")      # 뛰기 50 <= 120 − 60
    close = ask("곧 도착", 105)                   # 95초 뒤
    assert close["answer"] == "sprint"                                      # 전속력 32 <= 95 − 60, 뛰기 50은 안 된다
    tight = ask("곧 도착", 60)                    # 50초 뒤
    assert tight["answer"] == "tight"                                       # 여유를 두면 안 되지만, 버스보다는 먼저 닿는다
    assert (tight["headline"], tight["detail"]) == ("전속력으로 달리세요", ["버스 곧 도착", "놓칠 수도 있어요", "다음 버스 17분 뒤"])
    late = ask("곧 도착", 30)                     # 20초 뒤
    assert late["answer"] == "unlikely"
    assert (late["headline"], late["detail"]) == ("다음 버스를 타세요", ["버스 곧 도착", "이번 버스는 어려워요", "다음 버스 17분 뒤"])
    # 버스가 멀리 있을 때는 같은 20초여도 "못 탑니다"다. (실제로는 드문 경우지만 갈리는 것을 본다)
    plain = ask("20초후[1번째 전]", 30)
    assert (plain["busInLastSection"], plain["answer"]) == (False, "miss")
    # 버스 시간을 모르면 바로 앞 구간도 아니다.
    assert build_answer(STOP, start, [], None, [], [], {}, {}, NOW)["busInLastSection"] is False


# ---------------------------------------------------------------- 정류소 목록 주소
def test_stops_endpoint_lists_the_stops_of_a_route(client, monkeypatch):
    got = client.get("/api/stops/100100118")
    assert got.status_code == 200
    assert got.json() == {"routeId": "100100118", "routeName": "753", "stops": [
        {"seq": 51, "id": "119000076", "arsId": "20169", "name": "숭실대중문앞", "lat": 37.49515, "lng": 126.957055,
         "direction": "상도동"}]}
    # 노선 ID의 모양이 다르면 서울시를 부르지 않고 거절한다. 목록을 못 받으면 503이다.
    assert client.get("/api/stops/abc").status_code == 400
    assert client.get("/api/stops/999999999").status_code == 503
    monkeypatch.setenv("ALLOWED_ROUTES", "100100118")
    assert client.get("/api/stops/999999999").status_code == 403


def test_endpoint_says_too_far_without_asking_for_a_route(client):
    # 정류소에서 북쪽으로 약 50 km. 내 위치가 크게 틀렸거나 정말 먼 곳에 있을 때다.
    test_client, calls = client, client.calls
    body = {"routeId": "100100118", "stopId": "119000076", "lat": STOP.lat + 0.45, "lng": STOP.lng}
    data = test_client.post("/api/run-or-not", json=body).json()
    assert (data["answer"], data["headline"]) == ("far", "정류소가 너무 멀어요")
    assert data["detail"] == ["약 50 km 떨어져 있어요"]
    assert data["mySec"] is None and data["busEtaSec"] is None
    # 걷는 길과 도착 예측, 신호는 부르지 않는다. 한도를 아낀다.
    assert [c[0] for c in calls] == ["stops"]
    # 3 km 안이면 평소처럼 계산한다.
    near = test_client.post("/api/run-or-not", json=dict(body, lat=STOP.lat + 0.02)).json()
    assert near["answer"] != "far"


# ---------------------------------------------------------------- 지도에서 누른 횡단보도의 지금 신호
ENDS = {"aLat": 37.49515, "aLng": 126.95700, "bLat": 37.49535, "bLng": 126.95700}


def test_signal_endpoint_tells_the_light_now(client):
    # 4초 전에 찍힌 "빨강, 50초 남음" → 지금은 빨강 약 46초 남음 (초록까지)
    r = client.get("/api/signal", params={"itst": "2589", **ENDS})
    assert r.status_code == 200
    data = r.json()
    assert data["live"] is True and data["green"] is False
    assert data["remainSec"] == pytest.approx(46, abs=1.5)
    assert data["pattern"] is None                  # 재 둔 모양이 없으면 비어 있다
    assert ("tdata", "2589") in client.calls


def test_ahead_lights_follow_the_timetable_after_the_light_now():
    # 지도 팝업의 신호 시계: 지금 빨강 22초 남음, 시간표는 초록 30초·빨강 90초 되풀이 → 그 뒤 초록 30, 빨강 90, ...
    def state_at(at):
        x = (at + 98) % 120          # 지금(0초)은 바퀴의 98초째: 빨강(30~120초)이 22초 남았다
        return {"green": True, "remainSec": 30 - x} if x < 30 else {"green": False, "remainSec": 120 - x}
    got = runornot_api.ahead_lights(state_at, {"green": False, "remainSec": 22.0}, 0.0)
    assert [g for g, _ in got[:3]] == [True, False, True]
    assert got[0][1] == pytest.approx(30, abs=0.6) and got[1][1] == pytest.approx(90, abs=0.6)
    # 시간표가 받은 지금 불과 어긋나면 쓰지 않는다
    assert runornot_api.ahead_lights(state_at, {"green": True, "remainSec": 10.0}, 0.0) is None
    assert runornot_api.ahead_lights(lambda at: None, {"green": False, "remainSec": 22.0}, 0.0) is None


def test_signal_endpoint_refuses_unknown_intersections(client):
    assert client.get("/api/signal", params={"itst": "9999", **ENDS}).status_code == 404
    assert client.get("/api/signal", params={"itst": "abc", **ENDS}).status_code == 422


def test_crossing_marks_carry_the_intersection_for_the_live_light():
    from walkroute import crosswalks_with_signals, parse_tmap_route
    marks: list = []
    crosswalks_with_signals(parse_tmap_route(ROUTE), [SIGNAL], [GATE], {}, {}, 1_795_923_000.0, marks=marks)
    assert marks[0]["itstId"] == "2589" and len(marks[0]["ends"]) == 2


def test_signal_endpoint_says_when_the_intersection_gives_no_countdown(client, monkeypatch):
    async def blank(_client, itst_id, fresh=False):
        now = runornot_api.time.time()
        return now - 1, tdata_row(now - 3, et=("stop-And-Remain", 36001), se=("stop-And-Remain", 36001))
    monkeypatch.setattr(runornot_api, "fetch_signal", blank)
    monkeypatch.setattr(runornot_api, "SIGNAL_RETRY_WAIT_SEC", 0)
    got = client.get("/api/signal", params={"itst": "2589", **ENDS}).json()
    assert got == {"live": False, "reason": "no-countdown"}


def test_signal_endpoint_says_changing_when_the_light_is_turning(client, monkeypatch):
    # 색이 바뀌는 순간(남은 시간 1초)의 값은 버린다. 다시 받아도 그러면 "changing" — 화면이 몇 초 뒤 다시 묻는다.
    # 남은 시간을 아예 안 주는 교차로(no-countdown)와 갈라야 한다. 그쪽은 화면이 그만 묻는다 (2026-12-05 숭실대후문)
    async def turning(_client, itst_id, fresh=False):
        now = runornot_api.time.time()
        return now, tdata_row(now, nt=("stop-And-Remain", 10), st=("stop-And-Remain", 10))
    monkeypatch.setattr(runornot_api, "fetch_signal", turning)
    monkeypatch.setattr(runornot_api, "SIGNAL_RETRY_WAIT_SEC", 0)
    got = client.get("/api/signal", params={"itst": "2589", **ENDS}).json()
    assert got == {"live": False, "reason": "changing"}


def test_fetch_walk_reuses_route_while_i_walk_along_it(monkeypatch):
    # 안내 중 30초마다 다시 구해도, 받은 길 위에 있으면 TMAP을 다시 부르지 않는다 (하루 1,000번)
    import asyncio
    from test_walkroute import _walk3
    from walkroute import parse_tmap_route
    data, x = _walk3()
    calls = []

    async def fake_json(client, kind, method, url, **kw):
        calls.append(kw["json"]["startX"])
        return data

    async def no_osm(start, end):   # 우리 도로망이 못 찾아 TMAP으로 받는 때
        return None

    monkeypatch.setattr(runornot_api, "osm_walk", no_osm)
    monkeypatch.setenv("TMAP_APP_KEY", "test")
    monkeypatch.setattr(runornot_api, "_json", fake_json)
    monkeypatch.setattr(runornot_api, "_walks", {})
    monkeypatch.setattr(runornot_api, "_tmap_down_until", 0.0)
    end = (37.5, x(230))
    asyncio.run(runornot_api.fetch_walk(None, (37.5, x(0)), end))
    again = asyncio.run(runornot_api.fetch_walk(None, (37.5, x(60)), end))      # 60 m 걸었다
    assert len(calls) == 1 and 165 < parse_tmap_route(again).total_m < 175
    asyncio.run(runornot_api.fetch_walk(None, (37.502, x(60)), end))           # 길에서 벗어났다
    assert len(calls) == 2


def test_signals_are_fetched_per_district_and_shared(monkeypatch):
    import asyncio

    calls = []

    async def fake_json(_client, kind, method, url, **kwargs):
        calls.append(kwargs["params"].get("sggCd") or kwargs["params"].get("itstId"))
        await asyncio.sleep(0)
        if kwargs["params"].get("sggCd") == "11210":
            return [{"itstId": "2589", "trsmUtcTime": 1}, {"itstId": "2590", "trsmUtcTime": 1}]
        return [{"itstId": kwargs["params"].get("itstId"), "trsmUtcTime": 2}]

    monkeypatch.setattr(runornot_api, "_json", fake_json)
    monkeypatch.setattr(runornot_api, "_cache", {})
    monkeypatch.setattr(runornot_api, "_sgg_locks", {})
    monkeypatch.setattr(runornot_api, "_signal_sgg", {"2589": "11210", "2590": "11210"})
    monkeypatch.setenv("TDATA_API_KEY", "test-key")

    async def go():
        a, b = await asyncio.gather(runornot_api.fetch_signal(None, "2589"), runornot_api.fetch_signal(None, "2590"))
        c = await runornot_api.fetch_signal(None, "9999")   # 구를 모르는 교차로는 따로 부른다
        return a, b, c

    a, b, c = asyncio.run(go())
    assert a[1]["itstId"] == "2589" and b[1]["itstId"] == "2590" and c[1]["itstId"] == "9999"
    assert calls == ["11210", "9999"]      # 같은 구의 두 교차로는 한 번에


def test_fetch_walk_uses_osm_first_and_tmap_only_when_osm_finds_nothing(monkeypatch):
    # 2026-12-04부터 걷는 길은 우리 도로망(osm_walk) 먼저. 못 찾을 때(None)만 TMAP을 부른다
    import asyncio
    found = {"type": "FeatureCollection", "features": [], "properties": {"source": "osm"}}
    tmap_data = {"type": "FeatureCollection", "features": [{"type": "Feature"}]}
    osm_answers, tmap_calls = [found, None], []

    async def osm(start, end):
        return osm_answers.pop(0)

    async def tmap(client, kind, method, url, **kw):
        tmap_calls.append(1)
        return tmap_data

    monkeypatch.setattr(runornot_api, "WALK_FIRST", "osm")
    monkeypatch.setattr(runornot_api, "osm_walk", osm)
    monkeypatch.setattr(runornot_api, "_json", tmap)
    monkeypatch.setattr(runornot_api, "trim_start_loop", lambda d, s: d)
    monkeypatch.setattr(runornot_api, "_walks", {})
    monkeypatch.setattr(runornot_api, "_tmap_down_until", 0.0)
    monkeypatch.setenv("TMAP_APP_KEY", "test")
    got = asyncio.run(runornot_api.fetch_walk(None, (37.5, 127.0), (37.501, 127.0)))
    assert got is found and tmap_calls == []              # 우리 길을 찾으면 TMAP을 부르지 않는다
    got = asyncio.run(runornot_api.fetch_walk(None, (37.5, 127.0), (37.501, 127.0)))
    assert got is tmap_data and tmap_calls == [1]        # 못 찾으면 TMAP


def test_fetch_walk_without_tmap_key_gives_none_when_osm_finds_nothing(monkeypatch):
    import asyncio

    async def none(start, end):
        return None

    monkeypatch.setattr(runornot_api, "WALK_FIRST", "osm")
    monkeypatch.setattr(runornot_api, "osm_walk", none)
    monkeypatch.delenv("TMAP_APP_KEY", raising=False)
    assert asyncio.run(runornot_api.fetch_walk(None, (37.5, 127.0), (37.501, 127.0))) is None


def test_fetch_walk_tmap_first_setting_falls_back_to_osm_when_tmap_fails(monkeypatch):
    # WALK_FIRST=tmap(예전 방식): TMAP 하루 한도·실패·키 없음이면 OSM 도로망으로 직접 계산한 길을 쓴다
    import asyncio
    asked = []

    async def osm(start, end):
        asked.append((start, end))
        return {"type": "FeatureCollection", "features": [], "properties": {"source": "osm"}}

    async def quota(client, kind, method, url, **kw):
        return {"error": {"code": "QUOTA_EXCEEDED"}}

    monkeypatch.setattr(runornot_api, "WALK_FIRST", "tmap")
    monkeypatch.setattr(runornot_api, "osm_walk", osm)
    monkeypatch.setattr(runornot_api, "_json", quota)
    monkeypatch.setattr(runornot_api, "_walks", {})
    monkeypatch.setattr(runornot_api, "_tmap_down_until", 0.0)
    monkeypatch.setenv("TMAP_APP_KEY", "test")
    got = asyncio.run(runornot_api.fetch_walk(None, (37.5, 127.0), (37.501, 127.0)))
    assert got["properties"]["source"] == "osm" and runornot_api._walks == {}   # 직접 계산한 길은 기억하지 않는다
    monkeypatch.delenv("TMAP_APP_KEY")
    asyncio.run(runornot_api.fetch_walk(None, (37.5, 127.0), (37.501, 127.0)))
    assert len(asked) == 2


def test_osm_walk_wait_uses_signal_guess_when_clock_cannot(monkeypatch):
    """신호 시계로 못 하면 곁 신호 교차로의 어림(답의 시간에 더하는 것과 같은 값), 곁에 없으면 None."""
    import signal_wait
    from signals import Intersection
    monkeypatch.setattr(signal_wait, "guess_wait", lambda itst, length, at=None: 41.0 if itst == "7" else 0.0)
    inters = [Intersection("7", "교차로", 37.5, 127.0)]
    wait = runornot_api._osm_wait(lambda _i: (lambda *a: None), inters)
    path = ((37.5001, 127.0), (37.5001, 127.0002))
    assert wait(37.5001, 127.0001, path, 0.0) == 41.0
    assert wait(37.51, 127.01, path, 0.0) is None
    clock = runornot_api._osm_wait(lambda _i: (lambda *a: 5.0), inters)
    assert clock(37.5001, 127.0001, path, 0.0) == 5.0


def test_exit_time_replaces_the_indoor_piece_of_the_walk():
    # 건물 안에서 출발하면 osmwalk가 입구까지의 조각(indoor)을 넣는다. 건물 나오는 시간이 들어가면 그 조각은 빼고 센다
    # (2026-12-05 레지던스홀: 걷기 61초에 나오는 시간 60초를 그대로 더해 건물 안을 두 번 셌다)
    def line(a, b, m, indoor=False):
        props = {"distance": m, "facilityType": "11", **({"indoor": True} if indoor else {})}
        return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [a, b]}, "properties": props}
    walk = {"type": "FeatureCollection", "features": [
        line([127.0, 37.5], [127.0, 37.50027], 30.0, indoor=True), line([127.0, 37.50027], [127.0, 37.50117], 100.0)]}
    assert runornot_api.start_indoor_m(walk) == 30.0
    s, t = (37.5, 127.0), (37.50117, 127.0)
    none, _ = runornot_api.ground_times(s, t, walk, [], [], {}, {}, 0.0, 0.0)
    out, info = runornot_api.ground_times(s, t, walk, [], [], {}, {}, 0.0, 60.0)
    assert none["walk"] == pytest.approx(130 / 1.2, abs=1)      # 나오는 시간이 없으면 건물 안도 걷는 길로
    assert out["walk"] == pytest.approx(60 + 100 / 1.2, abs=1)  # 있으면 그 시간 + 건물 밖 길만
    assert info["walkM"] == 130                                 # 화면의 거리는 그대로
    # 건물 안 조각이 맨 앞이 아니면(도착 쪽 건물) 빼지 않는다
    back = {"type": "FeatureCollection", "features": list(reversed(walk["features"]))}
    assert runornot_api.start_indoor_m(back) == 0.0


def test_building_gives_the_outline_of_the_building_around_me(monkeypatch):
    import osmwalk

    class FakeGraph:
        def building_at(self, lat, lng):
            return 7 if (37.0 < lat < 37.001 and 127.0 < lng < 127.001) else None

        def outline(self, k):
            return [(37.0, 127.0), (37.0, 127.001), (37.001, 127.001), (37.001, 127.0)]

    monkeypatch.setattr(osmwalk, "graph", lambda: FakeGraph())
    app = FastAPI()
    app.include_router(router)
    c = TestClient(app)
    inside = c.post("/api/building", json={"lat": 37.0005, "lng": 127.0005}).json()
    assert inside["outline"] == [[37.0, 127.0], [37.0, 127.001], [37.001, 127.001], [37.001, 127.0]]
    assert c.post("/api/building", json={"lat": 37.01, "lng": 127.0005}).json() == {"outline": None}
    assert c.post("/api/building", json={"lat": 10.0, "lng": 127.0}).status_code == 422   # 한국 밖
    monkeypatch.setattr(osmwalk, "graph", lambda: None)   # 도로망 파일이 없다
    assert c.post("/api/building", json={"lat": 37.0005, "lng": 127.0005}).json() == {"outline": None}


def test_walk_source_names_who_found_the_walk():
    # 우리 도로망(osmwalk)의 답은 "osm", TMAP의 답은 "tmap" (2026-12-05: 둘 다 "tmap"이라 어느 쪽이 답했는지 몰랐다)
    from runornot_api import walk_source
    assert walk_source({"type": "FeatureCollection", "features": [], "properties": {"source": "osm"}}) == "osm"
    assert walk_source({"type": "FeatureCollection", "features": []}) == "tmap"
