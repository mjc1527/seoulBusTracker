"""실시간 신호를 못 받을 때 신호 시간표(seoul-signal-clock)로 계산하는 것."""
import json

import pytest

import runornot_api
import signal_clock
from signals import pedestrian_readings
from test_runornot_api import ENDS, client  # noqa: F401 (fixture)
from test_walkroute import GATE

# 가짜 교차로: 주기 100초, 오프셋 0, A 링 40·60초. 남서 보행 신호는 A1(40)에서 켜지고 A0(100=0)에서 꺼진다.
PLAN = {"INT_NO": "1", "INT_NM": GATE.name, "INT_PLAN_NO": "1", "OPER_PLAN_HH": "0", "OPER_PLAN_MI": "0",
        "INT_OPER_CYCLE_VAL": "100", "INT_OPER_OFFSET_VAL": "0", "A_RING_1_PHASE_VAL": "40", "A_RING_2_PHASE_VAL": "60"}
PROFILE = {"intersection": GATE.name.replace(" ", ""), "signal": "swPdsg", "start": {"ring": "A", "index": 1, "lag": 0},
           "end": {"ring": "A", "index": 0, "lag": 0}, "samples": 2, "spread": 0}


@pytest.fixture
def clock_files(tmp_path, monkeypatch):
    plans, profiles = tmp_path / "plans.csv", tmp_path / "profiles.json"
    plans.write_text(",".join(PLAN) + "\n" + ",".join(PLAN.values()) + "\n", encoding="utf-8")
    profiles.write_text(json.dumps({"profiles": [PROFILE], "day_plans": []}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("SIGNAL_CLOCK_PLANS", str(plans))
    monkeypatch.setenv("SIGNAL_CLOCK_PROFILES", str(profiles))
    signal_clock.reset()
    yield
    signal_clock.reset()


def at_position(pos: float) -> float:
    """한국 시각 2026-12-03(목) 정오 무렵, 주기 안 위치가 pos인 때. 정오 = 43200초 = 위치 0."""
    return 1_796_266_800.0 + pos


def test_clock_row_looks_like_a_tdata_row(clock_files):
    row = signal_clock.clock_row(GATE.name, at_position(50))
    got = pedestrian_readings(row, at_position(50))
    assert list(got) == ["sw"] and got["sw"].is_green and got["sw"].remain_sec == pytest.approx(50)
    red = pedestrian_readings(signal_clock.clock_row(GATE.name, at_position(10)), at_position(10))["sw"]
    assert not red.is_green and red.remain_sec == pytest.approx(30)


def test_clock_row_is_none_without_data(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNAL_CLOCK_PLANS", str(tmp_path / "none.csv"))
    signal_clock.reset()
    assert signal_clock.clock_row(GATE.name, at_position(0)) is None
    signal_clock.reset()


def test_clock_row_is_none_for_unknown_intersection(clock_files):
    assert signal_clock.clock_row("없는 교차로", at_position(0)) is None


def test_signal_endpoint_falls_back_to_the_clock(client, monkeypatch):  # noqa: F811
    async def nothing(_client, itst_id, fresh=False):
        return None
    now = runornot_api.time.time()
    row = {"trsmUtcTime": now * 1000, **{f"{c}PdsgStatNm": "protected-Movement-Allowed" for c in ("nt", "st")},
           **{f"{c}PdsgRmdrCs": 200 for c in ("nt", "st")}}
    monkeypatch.setattr(runornot_api, "fetch_signal", nothing)
    monkeypatch.setattr(runornot_api, "SIGNAL_RETRY_WAIT_SEC", 0)
    monkeypatch.setattr(runornot_api, "clock_row", lambda name, t, itst=None: row if name == GATE.name else None)
    got = client.get("/api/signal", params={"itst": GATE.itst_id, **ENDS}).json()
    assert got["live"] is True and got["source"] == "clock" and got["green"] is True
    assert got["remainSec"] == pytest.approx(20, abs=1.5)


def test_signal_endpoint_without_clock_says_fetch(client, monkeypatch):  # noqa: F811
    async def nothing(_client, itst_id, fresh=False):
        return None
    monkeypatch.setattr(runornot_api, "fetch_signal", nothing)
    monkeypatch.setattr(runornot_api, "SIGNAL_RETRY_WAIT_SEC", 0)
    got = client.get("/api/signal", params={"itst": GATE.itst_id, **ENDS}).json()
    assert got == {"live": False, "reason": "fetch"}


def test_history_row_uses_the_schedule_on_weekdays(tmp_path, monkeypatch):
    # 지난 날 기록으로 만든 시간표: 주기 100초, 위상 20초(자정부터 센 초 mod 100), 초록 30초. 11:00~13:00
    path = tmp_path / "history.json"
    seg = {"begin": 39600, "finish": 46800, "cycle": 100.0, "phase": 20.0, "green": 30.0, "cycles": 70, "rms": 0.3}
    path.write_text(json.dumps({"dayType": "weekday", "schedule": {f"{GATE.itst_id}|swPdsg": [seg]}}), encoding="utf-8")
    monkeypatch.setenv("SIGNAL_HISTORY", str(path))
    monkeypatch.setenv("SIGNAL_CLOCK_PLANS", str(tmp_path / "none.csv"))   # 경찰청 시간표는 없다
    signal_clock.reset()
    noon = at_position(0)            # 2026-12-03(목) 12:00 = 43200초 → 주기 안 위치 (43200 − 20) mod 100 = 80
    got = pedestrian_readings(signal_clock.clock_row(GATE.name, noon, GATE.itst_id), noon)["sw"]
    assert not got.is_green and got.remain_sec == pytest.approx(20)
    got = pedestrian_readings(signal_clock.clock_row(GATE.name, noon + 25, GATE.itst_id), noon + 25)["sw"]
    assert got.is_green and got.remain_sec == pytest.approx(25)
    assert signal_clock.clock_row(GATE.name, noon + 2 * 86400, GATE.itst_id) is None   # 토요일: 평일 것만 있다
    assert signal_clock.clock_row(GATE.name, noon + 3 * 3600, GATE.itst_id) is None    # 15시: 토막이 없다
    assert signal_clock.clock_row(GATE.name, noon) is None                             # 교차로 번호를 모른다
    signal_clock.reset()


def test_history_row_picks_the_weekend_schedule_on_weekends(tmp_path, monkeypatch):
    path = tmp_path / "history.json"
    seg = lambda green: {"begin": 39600, "finish": 46800, "cycle": 100.0, "phase": 20.0, "green": green, "cycles": 0,
                         "rms": 0.0, "days": 3, "seen": 3}
    key = f"{GATE.itst_id}|swPdsg"
    path.write_text(json.dumps({"schedules": {"weekday": {key: [seg(30.0)]}, "weekend": {key: [seg(90.0)]}}}),
                    encoding="utf-8")
    monkeypatch.setenv("SIGNAL_HISTORY", str(path))
    monkeypatch.setenv("SIGNAL_CLOCK_PLANS", str(tmp_path / "none.csv"))
    signal_clock.reset()
    noon = at_position(0)   # 목요일 정오: 주기 안 위치 80
    assert not pedestrian_readings(signal_clock.clock_row(GATE.name, noon, GATE.itst_id), noon)["sw"].is_green
    sat = noon + 2 * 86400  # 토요일 정오: 초록 90초라 위치 80은 초록, 10초 남음
    got = pedestrian_readings(signal_clock.clock_row(GATE.name, sat, GATE.itst_id), sat)["sw"]
    assert got.is_green and got.remain_sec == pytest.approx(10)
    signal_clock.reset()


# ---------------------------------------------------------------- 실시간으로 확인하고 아끼기 (2026-12-04)
def _history_file(tmp_path, monkeypatch):
    """지난 날 기록 시간표: 주기 100초, 위상 20초, 초록 30초, 11:00~13:00 (평일)."""
    path = tmp_path / "history.json"
    seg = {"begin": 39600, "finish": 46800, "cycle": 100.0, "phase": 20.0, "green": 30.0, "cycles": 0, "rms": 0.0}
    path.write_text(json.dumps({"schedules": {"weekday": {f"{GATE.itst_id}|swPdsg": [seg]}}}), encoding="utf-8")
    monkeypatch.setenv("SIGNAL_HISTORY", str(path))
    monkeypatch.setenv("SIGNAL_CLOCK_PLANS", str(tmp_path / "none.csv"))
    signal_clock.reset()


def _live(t: float, late: float = 0.0) -> dict:
    """t에 받은 실시간 한 줄. 실제 신호가 시간표보다 late초 늦게 돈다."""
    pos = (t + 9 * 3600 - late - 20.0) % 100.0
    green = pos < 30.0
    return {"trsmUtcTime": t * 1000, "swPdsgStatNm": "protected-Movement-Allowed" if green else "stop-And-Remain",
            "swPdsgRmdrCs": round(((30.0 if green else 100.0) - pos) * 10)}


def test_a_live_row_that_matches_lets_the_clock_answer_without_calling(tmp_path, monkeypatch):
    _history_file(tmp_path, monkeypatch)
    noon = at_position(0)
    assert signal_clock.need_live(GATE.name, GATE.itst_id, noon)                 # 아직 확인하지 않았다
    assert signal_clock.clock_row(GATE.name, noon, GATE.itst_id, checked_only=True) is None
    signal_clock.learn(GATE.itst_id, _live(noon))
    assert not signal_clock.need_live(GATE.name, GATE.itst_id, noon + 600)
    row = signal_clock.clock_row(GATE.name, noon + 600, GATE.itst_id, checked_only=True)
    assert row["source"] == "history" and "swPdsgStatNm" in row
    signal_clock.reset()


def test_explain_tells_the_timetable_slot_and_when_it_was_checked(tmp_path, monkeypatch):
    """화면의 "11:00–13:00 시간표" 줄: 시간표 칸과, 실시간으로 맞았던 때 (2026-12-05)."""
    _history_file(tmp_path, monkeypatch)
    noon = at_position(0)
    assert signal_clock.explain(GATE.itst_id, "sw", noon) == {"slot": {"from": "11:00", "to": "13:00"}, "check": None}
    signal_clock.learn(GATE.itst_id, _live(noon))
    got = signal_clock.explain(GATE.itst_id, "sw", noon + 60)
    assert got["slot"] == {"from": "11:00", "to": "13:00"} and got["check"] == {"how": "time", "at": round(noon)}
    assert signal_clock.explain(GATE.itst_id, "sw", noon + 3 * 3600) == {"slot": None, "check": None}   # 15시: 토막 없음
    assert signal_clock.explain(None, "sw", noon) == {"slot": None, "check": None}
    signal_clock.reset()


def test_a_live_row_that_disagrees_keeps_calling_and_drops_that_timetable(tmp_path, monkeypatch):
    _history_file(tmp_path, monkeypatch)
    noon = at_position(0)
    signal_clock.learn(GATE.itst_id, _live(noon, late=10))
    assert signal_clock.need_live(GATE.name, GATE.itst_id, noon + 600)
    assert signal_clock.clock_row(GATE.name, noon + 600, GATE.itst_id) is None   # 틀린 시간표는 쓰지 않는다
    signal_clock.reset()


def test_gather_signals_skips_the_call_for_a_checked_intersection(monkeypatch):
    import asyncio
    called = []

    async def fetch(_client, itst_id, fresh=False):
        called.append(itst_id)
        return None

    row = {"trsmUtcTime": 1, "swPdsgStatNm": "stop-And-Remain", "swPdsgRmdrCs": 300, "source": "history"}
    monkeypatch.setattr(runornot_api, "fetch_signal", fetch)
    monkeypatch.setattr(runornot_api, "_cache", {})
    monkeypatch.setattr(signal_clock, "need_live", lambda name, itst, now: itst != GATE.itst_id)
    monkeypatch.setattr(runornot_api, "clock_row", lambda name, now, itst=None, checked_only=False:
                        row if checked_only and itst == GATE.itst_id else None)
    received = {}
    other = type("I", (), {"name": "다른곳", "itst_id": "999"})()
    asyncio.run(runornot_api._gather_signals(None, [GATE, other], received, 100.0))
    assert received[GATE.itst_id] == (100.0, row) and called == ["999"]


def test_a_district_response_checks_every_intersection_in_it(monkeypatch):
    import asyncio
    learned = []

    async def fake_json(_client, kind, method, url, **kwargs):
        return [{"itstId": "2589", "trsmUtcTime": 1}, {"itstId": "2590", "trsmUtcTime": 1}]

    monkeypatch.setattr(runornot_api, "_json", fake_json)
    monkeypatch.setattr(runornot_api, "_cache", {})
    monkeypatch.setattr(runornot_api, "_sgg_locks", {})
    monkeypatch.setattr(runornot_api, "_signal_sgg", {"2589": "11210"})
    monkeypatch.setattr(signal_clock, "learn", lambda itst, row, name=None: learned.append(itst))
    monkeypatch.setenv("TDATA_API_KEY", "test-key")
    asyncio.run(runornot_api.fetch_signal(None, "2589"))
    assert learned == ["2589", "2590"]      # 부른 교차로만이 아니라 그 구 응답 전부로 확인한다
