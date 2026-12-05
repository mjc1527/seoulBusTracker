"""직접 재서 배운 신호(signal_taps)를 걷는 시간 계산·지도 팝업에 쓰는지 (2026-12-04)."""
import json

from seoul_crosswalk_signal.history import day_type, kst_midnight
from seoul_crosswalk_signal.taps import band_of

import runornot_api
import signal_taps
from test_runornot_api import client  # noqa: F401 (fixture)
from test_walkroute import DEPARTED, GATE, NO_SIGNAL, ROUTE, SIGNAL
from walkroute import _middle, crosswalks_with_signals, parse_tmap_route

KEY = "06-0000000001"
CYCLE, GREEN = 130.0, 23.0


def _write(tmp_path, monkeypatch, at=DEPARTED, phase=None, usable=True, where=None):
    """at 시각의 요일 종류·시간대 칸에 배운 결과 하나를 둔 파일. phase를 안 주면 at에 초록이 막 켜진다."""
    midnight = kst_midnight(at)
    second = at - midnight
    fit = {"cycle": CYCLE, "phase": second % CYCLE if phase is None else phase, "green": GREEN, "prob": 0.99,
           "taps": 6, "inliers": 6, "days": 1, "usable": usable}
    if where is None:
        middle = _middle(parse_tmap_route(ROUTE).crossings[0])
        where = [middle[0], middle[1], 20]
    path = tmp_path / "signal_taps.json"
    path.write_text(json.dumps({"where": {KEY: where},
                                "fits": {KEY: {day_type(midnight): {str(band_of(second)): fit}}}}), encoding="utf-8")
    monkeypatch.setenv("SIGNAL_TAPS", str(path))
    signal_taps.reset()


def test_light_counts_down_from_the_learned_phase(tmp_path, monkeypatch):
    _write(tmp_path, monkeypatch)
    assert signal_taps.light(KEY, DEPARTED) == {"green": True, "remainSec": GREEN}
    assert signal_taps.light(KEY, DEPARTED + 30) == {"green": False, "remainSec": CYCLE - 30}
    assert signal_taps.light("06-9", DEPARTED) is None


def test_unusable_fit_and_missing_file_give_nothing(tmp_path, monkeypatch):
    _write(tmp_path, monkeypatch, usable=False)
    assert signal_taps.light(KEY, DEPARTED) is None
    monkeypatch.setenv("SIGNAL_TAPS", str(tmp_path / "none.json"))
    signal_taps.reset()
    assert signal_taps.nearest(37.5, 126.95) is None


def test_for_walk_narrows_green_by_the_margin(tmp_path, monkeypatch):
    _write(tmp_path, monkeypatch)
    m = signal_taps.MARGIN_SEC
    signal, green, red = signal_taps.for_walk(KEY, DEPARTED, DEPARTED + 60)
    assert (green, red) == (GREEN - 2 * m, CYCLE - GREEN + 2 * m)
    # 초록이 막 켜진 순간이지만 4초 늦게 켜질 수도 있다 → 빨강, 4초 남음
    assert signal.t == 0 and not signal.is_green and abs(signal.remain_sec - m) < 1e-6


def test_learned_signal_beats_the_data_file_and_is_marked(tmp_path, monkeypatch):
    _write(tmp_path, monkeypatch)
    route = parse_tmap_route(ROUTE)
    marks: list = []
    crosswalks, unknown = crosswalks_with_signals(route, [SIGNAL, NO_SIGNAL], [], {}, {}, DEPARTED, marks=marks)
    assert unknown == 0 and len(crosswalks) == 1
    cw = crosswalks[0]
    assert cw.signal is not None and cw.pattern == ((cw.green_sec, cw.red_sec),)
    assert cw.green_sec == GREEN - 2 * signal_taps.MARGIN_SEC
    assert [(m["kind"], m["source"], m["learnedKey"]) for m in marks] == [("signal", "learned", KEY)]


def test_learned_signal_also_covers_crossings_without_any_data(tmp_path, monkeypatch):
    _write(tmp_path, monkeypatch)
    route = parse_tmap_route(ROUTE)
    crosswalks, unknown = crosswalks_with_signals(route, [], [], {}, {}, DEPARTED)
    assert unknown == 0 and len(crosswalks) == 1


def test_far_or_band_changing_learned_signal_is_not_used(tmp_path, monkeypatch):
    route = parse_tmap_route(ROUTE)
    _write(tmp_path, monkeypatch, where=[37.6, 127.1, 20])   # 먼 곳에서 배운 신호
    marks: list = []
    crosswalks_with_signals(route, [SIGNAL], [], {}, {}, DEPARTED, marks=marks)
    assert [(m["source"], m["learnedKey"]) for m in marks] == [("data", None)]
    # 닿기 전에 시간대 칸이 바뀌면(다른 칸에는 배운 것이 없다) 쓰지 않는다
    midnight = kst_midnight(DEPARTED)
    edge = midnight + 13 * 3600 - 10   # 13시 칸 경계 10초 전
    _write(tmp_path, monkeypatch, at=edge)
    assert signal_taps.for_walk(KEY, edge, edge + 200) is None


def test_endpoint_answers_learned_signals_without_calling(client, tmp_path, monkeypatch):  # noqa: F811
    _write(tmp_path, monkeypatch, at=DEPARTED)
    monkeypatch.setattr(runornot_api.time, "time", lambda: DEPARTED + 30)
    got = client.get("/api/signal-learned", params={"key": KEY}).json()
    # 앞으로의 불(신호 시계): 지금 빨강이 끝나면 초록 23초, 빨강 107초 ... (배운 한 바퀴 130초)
    assert got.pop("ahead")[:2] == [[True, GREEN], [False, CYCLE - GREEN]]
    assert got == {"live": True, "green": False, "remainSec": CYCLE - 30, "pattern": None, "source": "learned",
                   "slot": {"from": "10:00", "to": "13:00"}}
    assert client.get("/api/signal-learned", params={"key": "06-9"}).status_code == 404
    assert client.get("/api/signal-learned", params={"key": "a b"}).status_code == 422


def test_endpoint_accepts_place_named_keys(client):  # noqa: F811
    """걸으며 배운 신호의 이름은 "관리번호@위도,경도"다: 주소가 그 모양을 받는다 (모르는 이름이면 404)."""
    assert client.get("/api/signal-learned", params={"key": "1161@37.3960,126.7220"}).status_code == 404
