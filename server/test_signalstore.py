from datetime import datetime

import pytest

from runornot import Signal
from signalstore import KST, contradicts, get_pattern, load_store, patterns_at, put_pattern, save_store, time_band


def at(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=KST).timestamp()


SAT_NIGHT = at(2026, 11, 28, 23, 14)   # 토요일 밤
SUN_NOON = at(2026, 11, 29, 12, 30)    # 일요일 낮
NIGHT = ((35.0, 85.0),)                # 22227번 교차로에서 토요일 밤에 잰 모양
NOON = ((35.0, 95.0),)                 # 같은 곳에서 일요일 낮에 잰 모양. 빨강이 10초 길다


def test_time_band_uses_korean_time_weekday_and_hour():
    assert time_band(SAT_NIGHT) == "주말 밤"
    assert time_band(SUN_NOON) == "주말 낮"
    assert time_band(at(2026, 11, 30, 8, 30)) == "평일 아침"   # 월요일
    assert time_band(at(2026, 12, 4, 18, 0)) == "평일 저녁"    # 금요일
    assert time_band(at(2026, 12, 1, 0, 0)) == "평일 새벽"
    assert time_band(at(2026, 12, 1, 6, 59)) == "평일 새벽"
    assert time_band(at(2026, 12, 1, 7, 0)) == "평일 아침"
    assert time_band(at(2026, 12, 1, 23, 59)) == "평일 밤"


def test_pattern_is_kept_per_time_band():
    store = {}
    put_pattern(store, "22227", "wt", NIGHT, SAT_NIGHT)
    put_pattern(store, "22227", "wt", NOON, SUN_NOON)
    # 같은 시간대의 시각으로 물으면 그때 잰 모양이 나온다.
    assert get_pattern(store, "22227", "wt", at(2026, 11, 29, 14, 0)) == NOON
    assert get_pattern(store, "22227", "wt", at(2026, 11, 29, 22, 0)) == NIGHT
    # 재지 않은 시간대, 방향 이름, 교차로는 없다. 다른 시간대의 모양을 대신 주지 않는다.
    assert get_pattern(store, "22227", "wt", at(2026, 11, 30, 12, 30)) is None   # 평일 낮
    assert get_pattern(store, "22227", "et", SUN_NOON) is None
    assert get_pattern(store, "9999", "wt", SUN_NOON) is None
    assert get_pattern({}, "22227", "wt", SUN_NOON) is None


def test_put_pattern_replaces_the_same_band():
    store = {}
    put_pattern(store, 22227, "wt", NIGHT, SAT_NIGHT)                 # 번호가 수로 와도 된다
    put_pattern(store, "22227", "wt", ((36.0, 84.0),), SAT_NIGHT + 600)
    assert get_pattern(store, "22227", "wt", SAT_NIGHT + 900) == ((36.0, 84.0),)


def test_get_pattern_ignores_old_and_broken_entries():
    store = {}
    put_pattern(store, "22227", "wt", NOON, SUN_NOON)
    # 한 주 뒤의 같은 시간대에는 쓴다. 두 달 뒤에는 쓰지 않는다.
    assert get_pattern(store, "22227", "wt", at(2026, 12, 6, 12, 30)) == NOON
    assert get_pattern(store, "22227", "wt", at(2027, 1, 31, 12, 30)) is None
    # 파일을 손으로 고치다 망가진 값은 없는 것으로 본다.
    band = store["22227"]["주말 낮"]
    for broken in ({"pattern": [[0, 95]], "measured_at": SUN_NOON}, {"pattern": [["삼십오", 95]], "measured_at": SUN_NOON},
                   {"pattern": [], "measured_at": SUN_NOON}, {"pattern": [[35, 95]]}, "글자", None):
        band["wt"] = broken
        assert get_pattern(store, "22227", "wt", SUN_NOON) is None


def test_contradicts_when_the_remaining_time_is_too_long_for_the_pattern():
    # 밤에 잰 모양은 빨강이 85초까지다. 낮에 "빨강, 93초 남음"이 오면 모양이 바뀐 것이다.
    assert contradicts(Signal(0, False, 93), NIGHT) is True
    assert contradicts(Signal(0, False, 86), NIGHT) is False   # 2초까지는 봐준다
    assert contradicts(Signal(0, False, 40), NIGHT) is False   # 대부분의 값은 어긋나 보이지 않는다
    assert contradicts(Signal(0, True, 40), NIGHT) is True     # 초록은 35초까지다
    # 빨강이 두 가지인 모양은 긴 쪽까지 있을 수 있다.
    assert contradicts(Signal(0, False, 60), ((22.0, 62.0), (22.0, 34.5))) is False
    assert contradicts(Signal(0, False, 70), ((22.0, 62.0), (22.0, 34.5))) is True


def test_store_survives_saving_and_loading(tmp_path):
    path = str(tmp_path / "signal_patterns.json")
    assert load_store(path) == {}   # 파일이 없으면 빈 것
    store = {}
    put_pattern(store, "2589", "nt", ((22.0, 62.0), (22.0, 34.5)), SUN_NOON)
    put_pattern(store, "2589", "st", ((22.0, 62.0), (22.0, 34.5)), SUN_NOON)
    save_store(path, store)
    loaded = load_store(path)
    assert loaded == store
    assert get_pattern(loaded, "2589", "st", SUN_NOON) == ((22.0, 62.0), (22.0, 34.5))
    assert "주말 낮" in (tmp_path / "signal_patterns.json").read_text(encoding="utf-8")   # 사람이 읽을 수 있게 쓴다


def test_load_store_rejects_a_broken_file(tmp_path):
    path = tmp_path / "signal_patterns.json"
    path.write_text("{ 망가진 파일", encoding="utf-8")
    with pytest.raises(ValueError):
        load_store(str(path))
    path.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ValueError):
        load_store(str(path))


def test_patterns_at_gives_every_direction_of_the_band():
    store = {}
    put_pattern(store, "3082", "nt", ((29.0, 111.0),), SUN_NOON)
    put_pattern(store, "3082", "st", ((31.0, 109.0),), SUN_NOON)
    put_pattern(store, "3082", "wt", ((25.0, 78.0), (25.0, 12.0)), SAT_NIGHT)
    assert patterns_at(store, "3082", SUN_NOON) == {"nt": ((29.0, 111.0),), "st": ((31.0, 109.0),)}
    assert patterns_at(store, "3082", SAT_NIGHT) == {"wt": ((25.0, 78.0), (25.0, 12.0))}
    assert patterns_at(store, "9999", SUN_NOON) == {}


def test_store_with_odd_shapes_is_treated_as_empty():
    # 손으로 고치다 모양이 달라진 파일을 읽어도 오류가 나지 않는다.
    for broken in ({"2589": "글자"}, {"2589": {"주말 낮": "글자"}}, {"2589": {"주말 낮": ["nt"]}}, {"2589": None}, [], None):
        assert patterns_at(broken, "2589", SUN_NOON) == {}
        assert get_pattern(broken, "2589", "nt", SUN_NOON) is None
    # 수가 아닌 값(NaN, 무한대)이 든 모양은 없는 것으로 본다. 계산에 들어가면 오류가 난다.
    for bad in ([[float("nan"), 60]], [[22, float("inf")]]):
        store = {"2589": {"주말 낮": {"nt": {"pattern": bad, "measured_at": SUN_NOON}}}}
        assert get_pattern(store, "2589", "nt", SUN_NOON) is None
    nan_time = {"2589": {"주말 낮": {"nt": {"pattern": [[22, 60]], "measured_at": float("nan")}}}}
    assert get_pattern(nan_time, "2589", "nt", SUN_NOON) is None
