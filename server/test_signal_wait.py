import pytest

import signal_wait
from build_signal_wait import expected_wait, fill_by_neighbors, hour_values
from signal_wait import guess_wait

MODEL = {"lengthEdges": [10.0, 20.0], "lengthWaits": [25.0, 33.0, 45.0],
         "cits": {"7": [None] * 9 + [[120.0, 30.0]] + [None] * 14}}


@pytest.fixture(autouse=True)
def model(monkeypatch):
    monkeypatch.setattr(signal_wait, "_load", lambda: MODEL)


def test_expected_wait_is_red_squared_over_two_cycles():
    # 아무 때나 닿으면: 빨강에 닿을 확률 r/C × 빨강의 가운데쯤 r/2
    assert expected_wait(120.0, 30.0) == pytest.approx(90 * 90 / 240)
    assert expected_wait(60.0, 60.0) == 0.0


def test_guess_uses_the_nearby_intersection_at_the_nearest_hour():
    nine = 1_796_000_000 - (1_796_000_000 + 9 * 3600) % 86400 + 9 * 3600   # 한국 시간 09:00
    # 초록 30초 가운데 15 m를 뛰어 건너는 시간(15 / 2.2초)은 빼고 센다 (signal_wait.usable_green)
    want = expected_wait(120.0, 30.0 - 15.0 / 2.2)
    assert guess_wait("7", 15.0, nine) == pytest.approx(want)
    assert guess_wait("7", 15.0, nine + 5 * 3600) == pytest.approx(want)   # 14시 값이 없으면 가장 가까운 9시


def test_guess_falls_back_to_crossing_length_and_then_to_the_flat_wait(monkeypatch):
    assert guess_wait(None, 5.0) == 25.0
    assert guess_wait("없는 교차로", 25.0) == 45.0
    assert guess_wait(None, 0.0) == signal_wait.runornot.UNKNOWN_SIGNAL_WAIT_SEC   # 길이도 모른다
    monkeypatch.setattr(signal_wait, "_load", lambda: None)
    assert guess_wait("7", 25.0) == signal_wait.runornot.UNKNOWN_SIGNAL_WAIT_SEC


def test_build_takes_the_middle_signal_per_hour_and_fills_from_neighbors():
    seg = lambda cycle, green: {"begin": 9 * 3600, "finish": 10 * 3600, "cycle": cycle, "green": green}
    own = hour_values({"1|ntPdsg": [seg(100, 50)], "1|stPdsg": [seg(100, 20)], "1|etPdsg": [seg(100, 30)]})
    assert own["1"][9] == (100, 30) and own["1"][8] is None
    filled = fill_by_neighbors(own, {"1": (37.5, 127.0), "2": (37.501, 127.0)})
    assert filled["2"][9] == (100, 30) and filled["2"][10] is None
